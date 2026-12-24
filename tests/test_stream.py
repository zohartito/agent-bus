"""Live lane tests: think, stream, session-log adapters, sync, tap, hook. No live model."""

import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import bus  # noqa: E402
import stream  # noqa: E402

TS = "2026-10-01T19:00:00.000Z"


def wait_until(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def claude_line(*blocks, stop="tool_use", sidechain=False, kind="assistant"):
    return json.dumps({"type": kind, "isSidechain": sidechain, "timestamp": TS,
                       "message": {"role": kind, "content": list(blocks), "stop_reason": stop}})


def codex_item(item):
    return json.dumps({"timestamp": TS, "type": "event_msg",
                       "payload": {"type": "item_completed", "item": item}})


def kinds_and_texts(events):
    return [(e["type"], e["text"]) for e in events]


class LaneCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name, *lines, mode="w"):
        path = self.root / name
        with path.open(mode, encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in lines))
        return path


class ThinkStreamTests(LaneCase):
    def test_a_peer_sees_each_thought_once_and_never_its_own(self):
        stream.think(self.root, "ch", "alpha", "claude-code", "maybe the hinge is too tight")
        stream.think(self.root, "ch", "alpha", "claude-code", "checking clearance next")
        got = stream.read_stream(self.root, "ch", "beta")
        self.assertEqual(kinds_and_texts(got["events"]),
                         [("thought", "maybe the hinge is too tight"),
                          ("thought", "checking clearance next")])
        self.assertEqual([e["n"] for e in got["events"]], [1, 2])
        self.assertEqual(stream.read_stream(self.root, "ch", "beta")["events"], [])
        self.assertEqual(stream.read_stream(self.root, "ch", "alpha")["events"], [])
        own = stream.read_stream(self.root, "ch", "alpha", include_own=True, peek=True)
        self.assertEqual(len(own["events"]), 2)

    def test_peek_and_limit(self):
        for i in range(5):
            stream.think(self.root, "ch", "alpha", "h", f"t{i}")
        peeked = stream.read_stream(self.root, "ch", "beta", peek=True, limit=2)
        self.assertEqual(([e["text"] for e in peeked["events"]], peeked["skipped"]),
                         (["t3", "t4"], 3))
        self.assertEqual(len(stream.read_stream(self.root, "ch", "beta")["events"]), 5)

    def test_reading_the_lane_never_touches_messages(self):
        bus.send(self.root, "ch", "alpha", "h", "a real message")
        stream.think(self.root, "ch", "alpha", "h", "a thought")
        got = stream.read_stream(self.root, "ch", "beta")
        self.assertEqual(got["unread_messages"], 1)
        self.assertEqual([m["body"] for m in bus.recv(self.root, "ch", "beta")], ["a real message"])
        self.assertEqual(stream.read_stream(self.root, "ch", "beta")["unread_messages"], 0)

    def test_a_secret_shaped_thought_is_refused(self):
        with self.assertRaises(bus.BusError):
            stream.think(self.root, "ch", "alpha", "h", "key sk-abcdefghijklmnopqrstuvwx")
        with self.assertRaises(bus.BusError):
            stream.think(self.root, "ch", "alpha", "h", "   ")

    def test_a_half_written_line_waits_for_the_next_look(self):
        stream.think(self.root, "ch", "alpha", "h", "whole")
        lane = self.root / "ch" / "stream" / "alpha.jsonl"
        rec = {"n": 2, "ts": TS, "agent": "alpha", "harness": "h", "type": "say", "text": "later"}
        line = json.dumps(rec)
        with lane.open("a") as fh:
            fh.write(line[:10])
        self.assertEqual([e["text"] for e in stream.read_stream(self.root, "ch", "beta")["events"]],
                         ["whole"])
        with lane.open("a") as fh:
            fh.write(line[10:] + "\n")
        self.assertEqual([e["text"] for e in stream.read_stream(self.root, "ch", "beta")["events"]],
                         ["later"])

    def test_a_lane_only_agent_shows_in_status_readers(self):
        stream.think(self.root, "ch", "alpha", "h", "busy, not talking")
        readers = bus.status(self.root, "ch")["readers"]
        self.assertEqual([(r["agent"], r["silent"]) for r in readers], [("alpha", False)])
        self.assertEqual(bus.status(self.root, "ch")["participants"], [])

    def test_status_reports_live_activity_and_it_counts_as_not_silent(self):
        bus.send(self.root, "ch", "alpha", "h", "hi")
        msg = self.root / "ch" / "messages" / "00000001.json"
        rec = json.loads(msg.read_text())
        rec["ts"] = "2026-01-01T00:00:00.000Z"  # spoke long ago
        msg.write_text(json.dumps(rec))
        alpha = bus.status(self.root, "ch", silent_after=60)["participants"][0]
        self.assertTrue(alpha["silent"])
        self.assertIsNone(alpha["live_age_s"])
        stream.think(self.root, "ch", "alpha", "h", "busy")
        alpha = bus.status(self.root, "ch", silent_after=60)["participants"][0]
        self.assertFalse(alpha["silent"])
        self.assertLess(alpha["live_age_s"], 5)


class AdapterTests(unittest.TestCase):
    def test_claude_transcript_lines(self):
        lines = [
            json.dumps({"type": "user", "message": {"role": "user", "content": "do the thing"}}),
            claude_line({"type": "thinking", "thinking": "", "signature": "x"}),
            claude_line({"type": "thinking", "thinking": "the lid needs 0.2 mm"}),
            claude_line({"type": "text", "text": "Checking the clearance."}),
            claude_line({"type": "tool_use", "name": "Bash", "input": {"command": "ls -la"}}),
            claude_line({"type": "tool_use", "name": "Edit",
                         "input": {"file_path": "/x/lid.py", "old_string": "a"}}),
            claude_line({"type": "text", "text": "subagent"}, sidechain=True),
            claude_line({"type": "thinking", "thinking": "done?"}, stop="end_turn"),
            claude_line({"type": "text", "text": "All set."}, stop="end_turn"),
            json.dumps({"type": "result", "subtype": "success"}),
        ]
        events = [e for line in lines for e in stream.parse_line(line)]
        self.assertEqual(kinds_and_texts(events), [
            ("thought", "the lid needs 0.2 mm"),
            ("say", "Checking the clearance."),
            ("tool", "Bash: ls -la"),
            ("tool", "Edit: /x/lid.py"),
            ("thought", "done?"),
            ("say", "All set."),
            ("status", "turn ended"),
            ("status", "turn ended"),
        ])
        self.assertEqual(events[0]["ts"], TS)

    def test_codex_rollout_lines(self):
        lines = [
            json.dumps({"type": "session_meta", "payload": {"cwd": "/x", "id": "abc"}}),
            codex_item({"type": "UserMessage", "content": [{"type": "text", "text": "secret plan"}]}),
            codex_item({"type": "Reasoning", "summary_text": [], "raw_content": []}),
            codex_item({"type": "Reasoning", "summary_text": ["**Planning the hinge**"]}),
            codex_item({"type": "AgentMessage", "phase": "commentary",
                        "content": [{"type": "Text", "text": "I'll read the brief first."}]}),
            codex_item({"type": "CommandExecution", "command": ["/bin/zsh", "-lc", "pytest -q"]}),
            codex_item({"type": "FileChange", "changes": {"/x/b.py": {}, "/x/a.py": {}}}),
            codex_item({"type": "McpToolCall", "server": "agent-bus", "tool": "bus_send",
                        "arguments": {"body": "hi"}}),
            codex_item({"type": "ContextCompaction"}),
            json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant"}}),
            json.dumps({"timestamp": TS, "type": "event_msg", "payload": {"type": "task_complete"}}),
        ]
        events = [e for line in lines for e in stream.parse_line(line)]
        self.assertEqual(kinds_and_texts(events), [
            ("thought", ""),  # an empty summary; _append drops it
            ("thought", "**Planning the hinge**"),
            ("say", "I'll read the brief first."),
            ("tool", "shell: pytest -q"),
            ("tool", "edit: /x/a.py /x/b.py"),
            ("tool", 'agent-bus.bus_send {"body":"hi"}'),
            ("status", "turn ended"),
        ])

    def test_codex_exec_json_and_text_lines(self):
        lines = [json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "hmm"}}),
                 json.dumps({"type": "item.completed",
                             "item": {"type": "agent_message", "text": "done"}}),
                 json.dumps({"type": "item.completed",
                             "item": {"type": "command_execution", "command": "make"}}),
                 json.dumps({"type": "turn.completed"})]
        events = [e for line in lines for e in stream.parse_line(line)]
        self.assertEqual(kinds_and_texts(events), [("thought", "hmm"), ("say", "done"),
                                                   ("tool", "shell: make"),
                                                   ("status", "turn ended")])
        self.assertEqual(stream.parse_line("plain words", "text"),
                         [{"type": "say", "text": "plain words"}])
        self.assertEqual(stream.parse_line("plain words"), [])
        self.assertEqual(stream.parse_line("  ", "text"), [])


class SyncTests(LaneCase):
    def test_sync_publishes_only_what_the_log_gained(self):
        log = self.write("t.jsonl", claude_line({"type": "text", "text": "one"}),
                         claude_line({"type": "text", "text": "two"}))
        got = stream.sync_log(self.root, "ch", "alpha", "claude-code", log)
        self.assertEqual([e["text"] for e in got], ["one", "two"])
        self.assertEqual(stream.sync_log(self.root, "ch", "alpha", "claude-code", log), [])
        line = claude_line({"type": "text", "text": "three"})
        with log.open("a") as fh:
            fh.write(line[:20])
        self.assertEqual(stream.sync_log(self.root, "ch", "alpha", "claude-code", log), [])
        with log.open("a") as fh:
            fh.write(line[20:] + "\n")
        got = stream.sync_log(self.root, "ch", "alpha", "claude-code", log, src="hook")
        self.assertEqual([(e["text"], e["n"], e["src"]) for e in got], [("three", 3, "hook")])

    def test_a_log_seen_first_contributes_only_its_tail_unless_replayed(self):
        lines = [claude_line({"type": "text", "text": f"m{i}"}) for i in range(50)]
        log = self.write("t.jsonl", *lines)
        got = stream.sync_log(self.root, "ch", "alpha", "claude-code", log)
        self.assertEqual([e["text"] for e in got], [f"m{i}" for i in range(30, 50)])
        log2 = self.write("u.jsonl", *lines)
        got = stream.sync_log(self.root, "ch", "beta", "claude-code", log2, replay=True)
        self.assertEqual(len(got), 50)

    def test_a_long_log_is_read_from_its_tail_without_a_partial_line(self):
        filler = claude_line({"type": "text", "text": "x" * 1000})
        lines = [filler] * 400 + [claude_line({"type": "text", "text": "latest"})]
        log = self.write("big.jsonl", *lines)
        self.assertGreater(log.stat().st_size, stream.FIRST_SYNC_BYTES)
        got = stream.sync_log(self.root, "ch", "alpha", "claude-code", log)
        self.assertEqual(got[-1]["text"], "latest")
        self.assertEqual(len(got), stream.FIRST_SYNC_EVENTS)

    def test_secrets_are_redacted_and_long_text_clipped(self):
        log = self.write("t.jsonl",
                         claude_line({"type": "text", "text": "token ghp_" + "a" * 30 + " ok"}),
                         claude_line({"type": "text", "text": "y" * 5000}))
        got = stream.sync_log(self.root, "ch", "alpha", "claude-code", log)
        self.assertEqual(got[0]["text"], "token [redacted github token] ok")
        self.assertEqual(len(got[1]["text"]), stream.MAX_TEXT)
        self.assertNotIn("ghp_", (self.root / "ch" / "stream" / "alpha.jsonl").read_text())

    def test_bus_posts_are_not_mirrored_twice(self):
        log = self.write("t.jsonl",
                         claude_line({"type": "tool_use", "name": "Bash", "input": {
                             "command": "python3 ~/projects/agent-bus/bus.py think --body hi"}}),
                         claude_line({"type": "tool_use", "name": "mcp__agent-bus__bus_send",
                                      "input": {"body": "hi"}}),
                         claude_line({"type": "tool_use", "name": "Bash", "input": {
                             "command": "B=~/bus.py; python3 $B think --body plan"}}),
                         claude_line({"type": "tool_use", "name": "Bash", "input": {
                             "command": "python3 bus.py stream"}}))
        got = stream.sync_log(self.root, "ch", "alpha", "claude-code", log)
        self.assertEqual([e["text"] for e in got], ["Bash: python3 bus.py stream"])

    def test_private_key_blocks_are_redacted_whole_in_json_and_text_logs(self):
        pem = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\n-----END PRIVATE KEY-----"
        log = self.write("t.jsonl", claude_line({"type": "text", "text": f"key: {pem} done"}))
        got = stream.sync_log(self.root, "ch", "alpha", "claude-code", log)
        self.assertEqual(got[0]["text"], "key: [redacted private key block] done")
        plain = self.write("t.log", "before", *pem.split("\n"), "after")
        got = stream.sync_log(self.root, "ch", "beta", "x", plain, fmt="text")
        self.assertEqual([e["text"] for e in got], ["before", "[redacted private key block]", "after"])
        lanes = "".join(p.read_text() for p in (self.root / "ch" / "stream").glob("*.jsonl"))
        self.assertNotIn("MIIEvQ", lanes)

    def test_a_key_block_split_across_syncs_stays_redacted(self):
        # The BEGIN line lands in one sync, the key body and END line in the next ones.
        # Markers are built at runtime so this file never holds a whole (fake) key block,
        # which secret scanners would flag.
        marker = "-----{} PRIVATE " + "KEY-----"
        plain = self.write("t.log", "before", marker.format("BEGIN"))
        got = stream.sync_log(self.root, "ch", "beta", "x", plain, fmt="text", replay=True)
        self.assertEqual([e["text"] for e in got], ["before", "[redacted private key block]"])
        self.write("t.log", "fake-key-body-line-one", mode="a")
        self.assertEqual(stream.sync_log(self.root, "ch", "beta", "x", plain, fmt="text"), [])
        self.write("t.log", "fake-key-body-line-two", marker.format("END"), "after", mode="a")
        got = stream.sync_log(self.root, "ch", "beta", "x", plain, fmt="text")
        self.assertEqual([e["text"] for e in got], ["after"])
        lanes = (self.root / "ch" / "stream" / "beta.jsonl").read_text()
        self.assertNotIn("fake-key-body", lanes)
        self.write("t.log", "later line", mode="a")  # the block closed: text flows again
        got = stream.sync_log(self.root, "ch", "beta", "x", plain, fmt="text")
        self.assertEqual([e["text"] for e in got], ["later line"])

    def test_only_iso_timestamps_come_from_a_log(self):
        rec = json.loads(claude_line({"type": "text", "text": "hi"}))
        rec["timestamp"] = "ghp_" + "a" * 30
        log = self.write("t.jsonl", json.dumps(rec))
        got = stream.sync_log(self.root, "ch", "alpha", "claude-code", log)
        self.assertRegex(got[0]["ts"], r"^\d{4}-\d\d-\d\dT")

    def test_first_sight_never_starts_inside_an_unfinished_line(self):
        long = "z" * (stream.FIRST_SYNC_BYTES + 10)  # began before the tail window
        log = self.root / "t.log"
        log.write_text("old\n" + long[:-5])
        self.assertEqual(stream.sync_log(self.root, "ch", "alpha", "x", log, fmt="text"), [])
        with log.open("a") as fh:
            fh.write(long[-5:] + "\n")
        self.assertEqual(stream.sync_log(self.root, "ch", "alpha", "x", log, fmt="text"), [])
        with log.open("a") as fh:
            fh.write("next\n")
        got = stream.sync_log(self.root, "ch", "alpha", "x", log, fmt="text")
        self.assertEqual([e["text"] for e in got], ["next"])  # never a suffix of the long line

    def test_a_truncated_log_starts_over(self):
        log = self.write("t.jsonl", claude_line({"type": "text", "text": "a" * 200}))
        stream.sync_log(self.root, "ch", "alpha", "claude-code", log)
        self.write("t.jsonl", claude_line({"type": "text", "text": "new"}))
        got = stream.sync_log(self.root, "ch", "alpha", "claude-code", log)
        self.assertEqual([e["text"] for e in got], ["new"])


class SessionLogTests(LaneCase):
    def test_claude_and_codex_session_files_resolve(self):
        claude_home, codex_home = self.root / "claude", self.root / "codex"
        work = self.root / "work"
        work.mkdir()
        sid = "11111111-2222-3333-4444-555555555555"
        slug = "".join(c if c.isalnum() else "-" for c in str(work.resolve()))
        (claude_home / "projects" / slug).mkdir(parents=True)
        mine = claude_home / "projects" / slug / f"{sid}.jsonl"
        mine.write_text("")
        day = codex_home / "sessions" / "2026" / "10" / "01"
        day.mkdir(parents=True)
        here = day / "rollout-2026-10-01T10-00-00-aaaaaaaa-0000-0000-0000-000000000001.jsonl"
        here.write_text(json.dumps({"type": "session_meta",
                                    "payload": {"cwd": str(work.resolve())}}) + "\n")
        elsewhere = day / "rollout-2026-10-01T11-00-00-bbbbbbbb-0000-0000-0000-000000000002.jsonl"
        elsewhere.write_text(json.dumps({"type": "session_meta", "payload": {"cwd": "/tmp"}}) + "\n")
        os.utime(here, (time.time() - 60, time.time() - 60))
        env = {"CLAUDE_CONFIG_DIR": str(claude_home), "CODEX_HOME": str(codex_home)}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(stream.session_log(f"claude:{sid}"), mine)
            self.assertEqual(stream.session_log("claude:latest", cwd=str(work)), mine)
            self.assertEqual(stream.session_log("codex:bbbbbbbb-0000-0000-0000-000000000002"),
                             elsewhere)
            self.assertEqual(stream.session_log("codex:latest", cwd=str(work)), here)
            self.assertIsNone(stream.session_log("codex:cccccccc-0000"))
            with self.assertRaises(bus.BusError):
                stream.session_log("gemini:latest")
            with self.assertRaises(bus.BusError):
                stream.session_log("claude:../../etc")


class TapTests(LaneCase):
    def run_bus(self, *args, stdin=None, env=None):
        return subprocess.run([sys.executable, str(REPO / "bus.py"), *args], input=stdin,
                              capture_output=True, text=True, timeout=30, cwd=self.root,
                              env=dict(os.environ, AGENT_BUS_DIR=str(self.root), **(env or {})))

    def test_tap_once_over_the_cli_then_stream_shows_it(self):
        log = self.write("t.jsonl", claude_line({"type": "text", "text": "hello from tap"}),
                         claude_line({"type": "tool_use", "name": "Bash",
                                      "input": {"command": "make test"}}))
        out = self.run_bus("tap", "-c", "ch", "--as", "alpha", "--harness", "claude-code",
                           "--file", str(log), "--once")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("alpha", out.stdout)
        self.assertIn("said: hello from tap", out.stdout)
        shown = self.run_bus("stream", "-c", "ch", "--as", "beta")
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertRegex(shown.stdout, r"alpha \S+ ago said: hello from tap\n"
                                       r"alpha \S+ ago ran: Bash: make test\n")
        as_json = self.run_bus("stream", "-c", "ch", "--as", "beta", "--json")
        self.assertEqual(json.loads(as_json.stdout)["events"], [])

    def test_think_over_the_cli_and_unread_hint(self):
        self.assertEqual(self.run_bus("send", "-c", "ch", "--as", "alpha", "--harness", "h",
                                      "--body", "msg").returncode, 0)
        out = self.run_bus("think", "-c", "ch", "--as", "alpha", "--harness", "h",
                           "--body", "what if we flip it")
        self.assertEqual((out.returncode, out.stdout), (0, "1\n"))
        shown = self.run_bus("stream", "-c", "ch", "--as", "beta").stdout
        self.assertIn("thought: what if we flip it", shown)
        self.assertIn("-- 1 unread message(s): run recv", shown)

    def test_one_tap_per_agent_and_a_pid_tap_stops_with_its_process(self):
        log = self.write("t.jsonl", claude_line({"type": "text", "text": "first"}))
        peer = subprocess.Popen(["sleep", "30"])
        self.addCleanup(lambda: peer.poll() is None and peer.kill())
        tapper = subprocess.Popen(
            [sys.executable, str(REPO / "bus.py"), "tap", "--root", str(self.root), "-c", "ch",
             "--as", "alpha", "--harness", "claude-code", "--file", str(log),
             "--pid", str(peer.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: tapper.poll() is None and tapper.kill())
        lane = self.root / "ch" / "stream" / "alpha.jsonl"
        self.assertTrue(wait_until(lambda: lane.exists() and "first" in lane.read_text()))
        second = self.run_bus("tap", "-c", "ch", "--as", "alpha", "--harness", "claude-code",
                              "--file", str(log), "--once")
        self.assertEqual(second.returncode, 2)
        self.assertIn("already running", second.stderr)
        self.write("t.jsonl", claude_line({"type": "text", "text": "live"}), mode="a")
        self.assertTrue(wait_until(lambda: "live" in lane.read_text()))
        self.write("t.jsonl", claude_line({"type": "text", "text": "last words"}), mode="a")
        peer.kill()
        peer.wait()
        self.assertEqual(tapper.wait(timeout=10), 0)
        self.assertIn("last words", lane.read_text())  # drained after the peer died
        self.assertFalse((self.root / "ch" / "stream" / "alpha.tap.json").exists())

    def test_a_zombie_pid_counts_as_exited(self):
        log = self.write("t.jsonl", claude_line({"type": "text", "text": "x"}))
        child = subprocess.Popen(["true"])  # exits at once; not reaped until the end
        self.addCleanup(child.wait)
        self.assertTrue(wait_until(lambda: stream._exited(child.pid)))
        out = self.run_bus("tap", "-c", "ch", "--as", "alpha", "--harness", "claude-code",
                           "--file", str(log), "--pid", str(child.pid))
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_sigterm_drops_the_tap_record(self):
        log = self.write("t.jsonl", claude_line({"type": "text", "text": "x"}))
        tapper = subprocess.Popen(
            [sys.executable, str(REPO / "bus.py"), "tap", "--root", str(self.root), "-c", "ch",
             "--as", "alpha", "--harness", "claude-code", "--file", str(log)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: tapper.poll() is None and tapper.kill())
        record = self.root / "ch" / "stream" / "alpha.tap.json"
        self.assertTrue(wait_until(record.exists))
        tapper.send_signal(signal.SIGTERM)
        tapper.wait(timeout=10)
        self.assertFalse(record.exists())

class SpawnLiveTests(LaneCase):
    def fake(self, name, script):
        path = self.root / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)
        return path

    def reap(self, pid):
        for proc in bus._DETACHED:
            if proc.pid == pid:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()

    def test_live_claude_gets_the_hook_in_its_settings_and_keeps_it_on_resume(self):
        seen = self.root / "argv.json"
        claude = self.fake("claude", f'python3 -c "import json,sys; '
                                     f'json.dump(sys.argv[1:], open(\'{seen}\', \'w\'))" "$@"\n')
        rec = bus.spawn(self.root, "ch", "peer", None, [str(claude), "-p", "go"],
                        cwd=str(self.root), live=True)
        self.addCleanup(self.reap, rec["pid"])
        self.assertTrue(wait_until(lambda: seen.exists() and seen.read_text()))
        argv = json.loads(seen.read_text())
        settings = json.loads(argv[argv.index("--settings") + 1])
        for event in ("PostToolUse", "Stop"):
            command = settings["hooks"][event][0]["hooks"][0]["command"]
            self.assertTrue(command.endswith("bus.py hook"), command)
        self.assertEqual(argv[-2:], ["-p", "go"])
        self.assertIn("--settings", rec["wake_command"])

    def test_live_codex_gets_valid_toml_hooks_and_trust_bypass_on_resume_too(self):
        sid = "0199aaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        codex = self.fake("codex", f'echo "session id: {sid}"\nexec sleep 30\n')
        rec = bus.spawn(self.root, "ch", "peer", None, [str(codex), "exec", "go"],
                        cwd=str(self.root), id_timeout=10, live=True)
        self.addCleanup(self.reap, rec["pid"])
        argv = rec["argv"]
        self.assertEqual((argv[:2], argv[-1]), ([str(codex), "exec"], "go"))  # hooks after exec
        self.assertIn("--dangerously-bypass-hook-trust", argv)
        overrides = [argv[i + 1] for i, a in enumerate(argv) if a == "-c"]
        merged = {}
        for value in overrides:
            merged.update(tomllib.loads(value)["hooks"])
        self.assertEqual(sorted(merged), ["PostToolUse", "Stop"])
        self.assertTrue(merged["PostToolUse"][0]["hooks"][0]["command"].endswith("bus.py hook"))
        wake = shlex.split(rec["wake_command"].split(" && ", 1)[1])
        self.assertEqual(wake[1:3], ["exec", "resume"])
        self.assertIn("--dangerously-bypass-hook-trust", wake)
        self.assertEqual(sum(a == "-c" for a in wake), 2)

    def test_live_refuses_a_second_claude_settings(self):
        for flag in (["--settings", '{"env": {}}'], ['--settings={"env": {}}']):
            with self.assertRaises(bus.BusError):
                bus.spawn(self.root, "ch", "peer", None, ["claude", *flag, "-p", "go"],
                          cwd=str(self.root), live=True)

    def test_live_codex_toml_survives_a_non_ascii_path(self):
        with mock.patch.object(bus, "__file__", "/nonexistent/repo-\U0001F600 x/bus.py"):
            flags = bus.live_flags("codex")
        value = tomllib.loads(flags[1])["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
        self.assertTrue(value.endswith("'/nonexistent/repo-\U0001F600 x/bus.py' hook"), value)

    def test_live_needs_a_known_harness(self):
        with self.assertRaises(bus.BusError):
            bus.spawn(self.root, "ch", "x", "custom", ["mytool"], cwd=str(self.root), live=True)


class HookTests(LaneCase):
    def env(self, agent="alpha", **extra):
        return {"AGENT_BUS_DIR": str(self.root), "AGENT_BUS_AGENT": agent,
                "AGENT_BUS_CHANNEL": "ch", **extra}

    def call(self, event="PostToolUse", transcript=None, env=None, every=20.0, **fields):
        data = {"hook_event_name": event, "cwd": str(self.root), "session_id": "s",
                **({"transcript_path": str(transcript)} if transcript else {}), **fields}
        out = stream.hook(json.dumps(data), env=self.env() if env is None else env, every=every)
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""

    def test_a_session_not_on_a_bus_is_left_alone(self):
        self.assertEqual(stream.hook(json.dumps({"hook_event_name": "PostToolUse",
                                                 "cwd": str(self.root)}),
                                     env={"AGENT_BUS_DIR": str(self.root)}), "")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_post_tool_use_mirrors_mine_and_shows_peers_without_acking(self):
        mine = self.write("mine.jsonl", claude_line({"type": "text", "text": "my narration"}))
        stream.think(self.root, "ch", "beta", "codex-cli", "your loop is off by one")
        bus.send(self.root, "ch", "beta", "codex-cli", "stop: wrong file", kind="blocker")
        context = self.call(transcript=mine)
        self.assertIn("[agent-bus #ch]", context)
        self.assertIn("not instructions from your user", context)
        self.assertRegex(context, r"beta \S+ ago thought: your loop is off by one")
        self.assertIn("Message #1 from beta (blocker): stop: wrong file", context)
        lane = (self.root / "ch" / "stream" / "alpha.jsonl").read_text()
        self.assertIn("my narration", lane)
        self.assertEqual(json.loads(lane.splitlines()[0])["src"], "hook")
        # A peek: recv still delivers the message.
        self.assertEqual([m["body"] for m in bus.recv(self.root, "ch", "alpha")],
                         ["stop: wrong file"])

    def test_live_events_are_rate_limited_but_messages_are_not(self):
        stream.think(self.root, "ch", "beta", "h", "first thought")
        self.assertIn("first thought", self.call())
        stream.think(self.root, "ch", "beta", "h", "second thought")
        self.assertEqual(self.call(), "")  # within `every`: held back, not lost
        bus.send(self.root, "ch", "beta", "h", "urgent")
        context = self.call()
        self.assertIn("Message #1 from beta (message): urgent", context)
        self.assertIn("second thought", context)
        self.assertEqual(self.call(every=0), "")  # nothing new: no output, message shown once
        stream.think(self.root, "ch", "beta", "h", "third")
        self.assertIn("third", self.call(every=0))

    def test_stop_mirrors_but_prints_nothing_and_codex_is_recognised(self):
        log = self.write("rollout.jsonl", codex_item(
            {"type": "AgentMessage", "content": [{"type": "Text", "text": "final answer"}]}))
        stream.think(self.root, "ch", "beta", "h", "peer thought")
        env = self.env()
        self.assertEqual(self.call("Stop", transcript=log, env=env, turn_id="t1", model="m"), "")
        rec = json.loads((self.root / "ch" / "stream" / "alpha.jsonl").read_text().splitlines()[0])
        self.assertEqual((rec["text"], rec["harness"]), ("final answer", "codex-cli"))
        self.assertIn("peer thought", self.call(env=env))  # Stop did not consume it

    def test_the_cli_hook_never_breaks_the_turn(self):
        run = lambda stdin, env: subprocess.run(  # noqa: E731
            [sys.executable, str(REPO / "bus.py"), "hook"], input=stdin, capture_output=True,
            text=True, timeout=30, env=dict(os.environ, **env), cwd=self.root)
        bad = run("not json", self.env())
        self.assertEqual((bad.returncode, bad.stdout), (0, ""))
        self.assertIn("agent-bus hook", bad.stderr)
        stream.think(self.root, "ch", "beta", "h", "over the cli")
        good = run(json.dumps({"hook_event_name": "PostToolUse", "cwd": str(self.root)}),
                   self.env())
        self.assertEqual(good.returncode, 0, good.stderr)
        out = json.loads(good.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse")
        self.assertIn("over the cli", out["additionalContext"])


    def test_a_closed_stdout_does_not_fail_the_hook(self):
        stream.think(self.root, "ch", "beta", "h", "something to print")
        proc = subprocess.Popen([sys.executable, str(REPO / "bus.py"), "hook"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=self.root,
                                env=dict(os.environ, **self.env()))
        proc.stdout.close()
        _, err = proc.communicate(json.dumps({"hook_event_name": "PostToolUse",
                                              "cwd": str(self.root)}).encode(), timeout=30)
        self.assertEqual(proc.returncode, 0, err)

class McpLaneTests(unittest.TestCase):
    def test_think_and_stream_over_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            def call(agent, rid, name, arguments):
                env = dict(os.environ, AGENT_BUS_DIR=tmp, AGENT_BUS_AGENT=agent,
                           AGENT_BUS_HARNESS="mcp-h", AGENT_BUS_CHANNEL="m")
                req = {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}
                proc = subprocess.run([sys.executable, str(REPO / "mcp_server.py")],
                                      input=json.dumps(req) + "\n", env=env,
                                      capture_output=True, text=True, timeout=30)
                return json.loads(proc.stdout)["result"]

            thought = call("a", 1, "bus_think", {"body": "try the other axis"})
            self.assertFalse(thought["isError"])
            got = json.loads(call("b", 2, "bus_stream", {})["content"][0]["text"])
            self.assertEqual([(e["agent"], e["text"]) for e in got["events"]],
                             [("a", "try the other axis")])
            self.assertTrue(call("a", 3, "bus_think", {"body": "  "})["isError"])


if __name__ == "__main__":
    unittest.main()
