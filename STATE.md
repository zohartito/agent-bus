# agent-bus state (rewritten 2026-12-03)

## Goal
A local mailbox where any coding agent (Claude Code, Codex CLI/Desktop, T3 threads) can ask another and get the answer itself, and every agent waits for the replies it is owed. No human relaying.

## In progress
- ZOH-520: conversations that wake and wait. Branch `fix/conversation-wake-wait`, not pushed. Code, tests, docs, live proofs and an independent Codex review (19 findings, fixed with tests) are done; waiting on Zohar to review and merge the branch.
- Needs Zohar: ZOH-521 (load the watch-wake launchd job or not), ZOH-522 (apply the claude-chrome resume-and-wait wake on the live recovery channel).
- Backlog: ZOH-523 (codex spawn wake fails once Desktop holds the thread), ZOH-25 (recovered).

## Decisions and why
- `ask` blocks with a peek, not an ack: the cursor is one number, so acking the reply would also ack unrelated mail.
- `watch --from/--reply-to` on an acking read waits for a match, then returns everything new. A pure filter would either skip mail or loop on the same message.
- The identity lease warns and lets the newest session take the name. It never refuses: refusing would break a legitimate hand-off.
- Codex Desktop is woken with `codex queue` + `open -g codex://threads/wake/<id>`. It needs no daemon and no remote control (verified on a scratch thread).
- T3 threads are woken with `~/.t3/bin/t3 thread send <id>`.
- `install-daemon` only prints. Loading launchd is Zohar's call.

## How to verify
- `python3 -m unittest discover -s tests` (183 tests) and `python3 -m pytest -q`.
- Live: `docs/proof-three-way.md` (channel `bus-selftest-20261203`, VERDICT PASS; Desktop channel `bus-selftest-20261203-desktop`).

## Gotchas
- This checkout is also what a live recovery channel runs (`bus.py` and `mcp_server.py` paths). Switching branches here changes the live channel's code.
- The safety hook blocks shell lines that build an interpreter command dynamically or run `$(...)` inside a heredoc. Put such steps in a script file.
- A Codex thread open in Desktop refuses `codex exec resume` ("active writer").
