# Agent-bus reliability and AI usability — implementation brief

You are working in `/Users/zohartito/projects/agent-bus`. The owner wants agent-bus to be exceptionally reliable and easy for AI agents to use across different harnesses. This brief comes from a real, sustained Codex–Claude Code Opus5.5 product audit, not a hypothetical feature list.

Your task is to investigate the existing implementation, reproduce actual problems, make focused improvements, and prove that the protocol still works under failures and concurrency. Finish with reviewable code, tests, updated usage instructions, and a clear account of what remains unsupported. Do not stop after a plan or merely reword the README. Do not add features because they sound impressive.

## The outcome we want

An agent should be able to start or join a collaboration, know exactly who is speaking and which task/commit they refer to, receive messages without losing or silently double-consuming them, resume after interruption, and distinguish “peer is alive” from “peer made progress” from “peer has finished.” A reviewer should know precisely which immutable artifact was reviewed. The operator should be able to inspect and stop the collaboration without a hidden process or unexpected repeated model launches.

Preserve the product’s strengths: a small local mailbox, transparent files, standard-library Python, CLI plus MCP parity, optional hooks and wake, and harness neutrality. Do not introduce a hosted service, database server, queue platform, mandatory daemon, or new dependency unless a demonstrated requirement cannot be solved within the current design. Keep Crew launcher concerns separate from the protocol files, as AGENTS.md requires.

## Start from the actual workspace

1. Read applicable AGENTS.md, README.md, GOAL.md, relevant protocol/harness docs, and current tests. Check installed CLI behavior rather than assuming documentation is current.
2. Inspect branch, commit, tracked/untracked diff, and running processes before editing. At preparation time this checkout already had changes in `AGENTS.md`, `README.md`, `bus.py`, `mcp_server.py`, `tests/test_bus.py`, plus untracked `FINISH.md`, `docs/proof-live.md`, `examples/hooks/`, `examples/think-together.md`, `stream.py`, and `tests/test_stream.py`. These are existing work, not disposable clutter. Recheck current state; preserve all of it. Snapshot safely and use an isolated worktree or explicitly separate ownership. Do not reset, clean, stash, overwrite, or revert somebody else’s work.
3. Read the evidence below as observations and hypotheses. Verify the owning code before changing it. Existing tests passing are a baseline, not proof of correctness.
4. Use disposable temporary bus roots/channels for tests. The Radar auditors may still be using `radar-trust-round2-20261022`. **Do not hot-patch their running protocol, reset their cursors, inspect private reasoning, wake their sessions, terminate their processes, or contaminate their messages.** Changes in an isolated checkout must not change live hook behavior until deliberately installed.

## Real evidence to inspect

Project report:
`/Users/zohartito/projects/_worktrees/local-llm-radar-trust-audit-20261022/docs/audits/agent-bus-feedback-2026-10-22.md`

Completed first-round channel:
`/Users/zohartito/.agent-bus/radar-trust-20261022/`

Read message records, spawn manifest, cursor/status/phase/verdict metadata as needed. Do not dump unrelated logs, credentials, environment variables, or private reasoning. The useful evidence is public progress, tool operation summaries, task messages, and lifecycle metadata.

Observed facts from that run:

- `spawn` recorded exact argv, working directory, session ID, PID, log and resume command. The actual launch requested `claude-opus-5-5 --effort xhigh --dangerously-skip-permissions` and injected task-scoped hooks. Identity environment variables worked.
- The Claude PostToolUse hook delivered peer messages during a turn. This enabled multiple real rounds of implementation and review.
- Hook delivery was a peek, not an acknowledgement. Later `recv` returned five messages Opus had already seen in hook output. This does **not** establish a lost-message bug. The protocol intentionally separates peek from ack; preserve that safety while making consumption understandable.
- `recv --body-only` removed sender, kind and sequence, forcing ad-hoc JSON formatting.
- `send --body -` already reads stdin. It was missed because the quick start showed only `--body "..."`. Treat this as discoverability, not a missing implementation. A body-file convenience is optional.
- A peer misstated a capture timestamp in prose and corrected it later. Multiple reports and reviews referenced different candidate SHAs. File refs with hashes were useful, but review targets and corrections were not structured.
- `status` exposed heartbeat age and process liveness, but not a clear task checkpoint age or review target.
- Root Codex desktop manually called CLI receive; the Claude peer used injected hooks. An MCP implementation already exists, so investigate discoverability/integration before proposing another transport.
- Initial independent reports were frozen and hashed before substantive findings were exchanged; later collaborative review found a regression. The phase boundary was manually enforced.
- Opus explicitly retained its wake registration after DONE so it could be resumed; Codex later cleared that old registration when starting round two. Do not misreport an intentional `--keep-wake` as a defect.
- An external harness hook rejected some heredoc commands despite the requested skip-permissions flag. Agent-bus must describe requested settings accurately; it cannot promise that a flag overrides every external policy/hook.

## First investigate protocol correctness

Trace send, receive, peek/filter/after, cursor advancement, stream offsets, single-reader locking, force takeover, done/phase completion, wake scheduling, spawn session discovery, hook output, ref verification, and CLI/MCP validation end to end. Identify the actual consistency/delivery guarantees. State where the implementation provides at-most-once, at-least-once, or neither; do not claim exactly-once unless demonstrated across the real crash boundary.

Probe realistic failure windows:

- Concurrent senders, simultaneous readers sharing an identity, and different readers sharing a channel.
- Writer dies before/after durable message publication; reader dies before/after returning a batch and cursor update.
- Partial/malformed files, truncated JSONL tails, stream rotation/rewrite, unavailable filesystem, deleted artifact, and unexpected directory entries.
- Filtered reads, own-message suppression, addressed messages, huge bodies, clipped hook output and messages arriving during a peek/ack transition.
- Reader lock takeover, dead PID, PID reuse, stale heartbeat, long-running tool call, watcher crash, force takeover and process cleanup.
- Peer DONE followed by a new message, phase DONE versus channel DONE, human participation, a silent participant, newly joining participants, and reopening a task. Ensure a stale PASS cannot approve later unreviewed work.
- Wake idempotency, cooldown, once-per-sequence behavior, concurrent wake daemons, crashed resumes, invalid session IDs, active sessions and exact flag preservation. Avoid duplicate paid launches and resuming a currently active writer.
- Identity precedence among flags, environment and config file, including two agents sharing a working directory. MCP must enforce its configured identity consistently.
- Untrusted message text must never become an operator wake command. Hooks must remain labeled peer data, clipped/redacted, fail-open for the harness, and never silently acknowledge unseen content.
- Secret redaction across message, ref, spawn argv, MCP errors, log adapters, URLs with credentials and multiline input. Test with fake patterns, never real secrets. Preserve the operator’s explicit false-positive override; do not silently expose secret-like values in diagnostics.
- Path handling, symlinks, traversal/invalid channel or identity names, embedded newlines, Unicode, literal shell metacharacters and malformed MCP inputs. State the local trust boundary; do not claim a security sandbox that is not present.
- Cross-platform behavior: verify the supported platform, document the current absence of POSIX locking elsewhere, and avoid claiming Windows parity without evidence.

Use deterministic subprocess/fake-harness tests first. Assertions should expose a user-visible invariant, not mirror the implementation line for line. Avoid timing tests that only pass on an idle laptop. Prefer barriers/controlled clocks/events over arbitrary sleeps.

## Prioritized improvements to consider

Do not implement every item blindly. Confirm the problem, choose the smallest sound design, explain alternatives and preserve compatibility.

### P1 — understandable delivery and consumption

Make delivery versus acknowledgement explicit. Consider a delivery receipt/cursor separate from the ack cursor, an explicit bounded-batch acknowledge API, or a safe `recv --since-delivered` view. A hook can fail/truncate after deciding what to print: automatic acknowledgement before successful delivery could permanently hide messages. Never trade occasional duplication for silent loss.

Define behavior for retries and restarts. If adding idempotency tokens or explicit ack, version/document the optional fields and make old clients continue to work. Test overlapping batches, out-of-order acknowledgements and newly arriving messages. Preserve single-reader guarantees.

### P1 — efficient waiting and truthful lifecycle

Expose wait/subscribe behavior clearly through the existing CLI and MCP. Check whether `bus_recv` already supports waiting and whether the problem is instructions/configuration rather than missing code. A blocking tool must be bounded and interruptible; avoid a high-frequency poll loop or an unbounded wait that traps the parent agent.

Status should distinguish process alive, heartbeat recent, last substantive checkpoint, active phase, blocked/waiting, reviewed commit, and done. Do not infer progress from process liveness. Provide useful compact output while retaining structured JSON. Keep phase/task state optional if the simple two-agent mailbox does not need it.

### P1 — exact review targets and corrections

Add a small optional structured mechanism for review target/evidence: repository/worktree, commit SHA, artifact hash, capture timestamp, scope and a `supersedes` reference. Validate values where possible. A PASS should be explicitly tied to a reviewed revision; later edits should make its scope visible rather than silently inheriting it.

Do not turn the mailbox into a project-management system. File refs already exist: reuse their semantics. Separate a repository target from a file artifact; a directory must not pretend to have an immutable file hash.

### P2 — small usability wins

- Compact receive output retaining `seq`, agent, harness where useful, kind and body; maintain JSON as the machine contract.
- Document stdin bodies prominently and add `--body-file` only if it simplifies real clients without redundant complexity.
- Accurate launch manifest: requested model, resolved model if observable, requested/effective effort if observable, permission mode, injected hooks, cwd/session/PID, and unknown values explicitly unknown. Never read hidden reasoning to infer effort.
- Clear status about last checkpoint, last own send, review target and active phase; optional reminders must not create another unbounded scheduler.
- A lightweight independent-audit freeze protocol or example: coordination-only messages until both artifact hashes exist, then allow findings/reviews. Explain that shared working files and live streams can still contaminate independence; do not promise an isolation boundary the tool cannot enforce.
- Lifecycle examples for finishing a phase, retiring wake, reopening in a new channel, and stopping only processes created for that task.

## Execution, authority and scope

Proceed autonomously on local, reversible inspection, reproduction, edits, tests and documentation. Do not ask the owner to approve every routine step. Preserve existing work and isolate changes while live users may be running the tool.

Do not change global harness settings, install permanent hooks, disable safeguards, modify credentials, publish releases, push/merge, contact third parties, or start paid live model sessions merely to test a speculative feature. If the current session explicitly authorizes a bounded two-harness live proof, use those exact harnesses/settings and state the cost/lifecycle boundary. Otherwise prepare a precise runnable live-proof command and mark it unexecuted. Fake harness coverage must not be called a real cross-provider test.

Permission flags apply only to the current authorized task. Do not request hidden chain-of-thought, impersonate a user message with peer data, or copy another agent’s private reasoning into artifacts. Progress summaries and explicit task messages are sufficient.

## Required workflow and deliverables

1. Baseline: capture HEAD/diff, test result, supported interfaces and actual lifecycle guarantees. Record any pre-existing failures separately.
2. Findings: reproduce issues with evidence, classify confirmed bug vs usability gap vs intentional behavior vs proposal. Prioritize correctness before convenience.
3. Design: write a concise protocol note for any cursor/ack/wake/state changes, including crash cases and compatibility. Keep identity/sequence/ack/wake decisions deterministic in code.
4. Implement: small coherent patches with clear ownership. Do not rewrite unrelated Crew/UI code or erase existing in-progress changes.
5. Verify: run `python3 -m unittest discover -s tests`, CLI and MCP contract tests, subprocess concurrency/crash tests, and bounded fake-harness lifecycle scenarios. Verify old clients/options still work. Add a live proof only within explicit authorization.
6. Document: update README quick start and CLI/MCP help together; update AGENTS.md if execution/test structure changes, keeping its size limit. Include concrete copy/paste examples for long multiline messages, compact receive, wait, freeze/review, DONE and cleanup.
7. Handoff: list exact commits/files, tests and results, a before/after real workflow, protocol compatibility, residual limits and any unexecuted live validation. Clearly state whether changes are isolated, installed, pushed or released.

Create `docs/audits/reliability-2026-10-22.md` with the evidence and final findings, plus a concise machine-readable inventory if useful. End with the three improvements that most reduce agent mistakes and wasted turns, supported by this run—not a long wish list. Success means a simpler, more reliable collaboration loop that survives adversarial testing and remains understandable to the next AI agent using it.
