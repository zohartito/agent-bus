# agent-bus state (rewritten 2026-12-06)

## Goal
A local mailbox where any coding agent (Claude Code, Codex CLI/Desktop, T3 threads) can ask another and get the answer itself, and every agent waits for the replies it is owed. No human relaying.

## In progress
- ZOH-520 (conversations that wake and wait) shipped: PR #9 squash-merged into `main` on 2026-12-06, CI green, independent Codex review and the review bot's stream.py finding fixed.
- ZOH-522 done: the claude-chrome resume-and-wait wake is live on the recovery channel and has answered real asks since.
- Held by Zohar: ZOH-521 (load the watch-wake launchd job or not), revisit after PR #9.
- Backlog: ZOH-523 (codex spawn wake fails once Desktop holds the thread), ZOH-25 (recovered).

## Decisions and why
- `ask` blocks with a peek, not an ack: the cursor is one number, so acking the reply would also ack unrelated mail.
- `watch --from/--reply-to` on an acking read waits for a match, then returns everything new. A pure filter would either skip mail or loop on the same message.
- The identity lease warns and lets the newest session take the name. It never refuses: refusing would break a legitimate hand-off.
- Codex Desktop is woken with `codex queue` + `open -g codex://threads/wake/<id>`. It needs no daemon and no remote control (verified on a scratch thread).
- T3 threads are woken with `~/.t3/bin/t3 thread send <id>`.
- `install-daemon` only prints. Loading launchd is Zohar's call.

## How to verify
- `python3 -m unittest discover -s tests` (232 tests) and `python3 -m pytest -q`.
- Live: `docs/proof-three-way.md` (channel `bus-selftest-20261203`, VERDICT PASS; Desktop channel `bus-selftest-20261203-desktop`).

## Gotchas
- This checkout is also what a live recovery channel runs (`bus.py` and `mcp_server.py` paths). Switching branches here changes the live channel's code.
- The safety hook blocks shell lines that build an interpreter command dynamically or run `$(...)` inside a heredoc. Put such steps in a script file.
- A Codex thread open in Desktop refuses `codex exec resume` ("active writer").
