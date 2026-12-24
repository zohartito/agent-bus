# Live proof: a three-way conversation that wakes and waits (2026-12-03)

Channel `bus-selftest-20261203` under `~/.agent-bus`, run from branch `fix/conversation-wake-wait` (commit `ab447a8` plus the templates in this commit). No human paste after kickoff. Linear: ZOH-520.

## Who

| Agent | Harness | Model | How it ran |
|---|---|---|---|
| `operator` | Claude Code (this session) | Opus 5.5 | asked with `bus.py ask`, from its Bash tool |
| `codex-peer` | Codex CLI 0.173.0, headless | gpt-6.2-astra, xhigh | `spawn`, then woken by `ask` |
| `claude-peer` | Claude Code, headless (`claude -p`) | Opus 5.5, effort high | `spawn`, then woken by `ask` |

The peers' standing instructions were [`examples/peer-instruction.md`](../examples/peer-instruction.md) (codex-peer) and [`examples/standing-reader.md`](../examples/standing-reader.md) (claude-peer), filled in, plus one line for the first run: "There is no question yet. Post a `ready` checkpoint and exit right away." So both had exited before the first question, and each first answer needed a wake.

## Kickoff (the only operator commands besides `ask`)

```bash
BUS=~/projects/agent-bus/bus.py; CH=bus-selftest-20261203
python3 $BUS send -c $CH --as operator --harness claude-code --kind plan --body "Self-test of three-way conversations. ..."
python3 $BUS spawn -c $CH --agent codex-peer --cwd "$PWD" -- codex exec -m gpt-6.2-astra \
    -c 'model_reasoning_effort="xhigh"' --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check "$(cat codex-prompt.md)"
python3 $BUS spawn -c $CH --agent claude-peer --cwd "$PWD" -- claude --model claude-opus-5-5 --effort high \
    --dangerously-skip-permissions -p "$(cat claude-prompt.md)"
```

`spawn` captured codex's session `01a23e13-92cf-78b3-a8fc-0ce03ca31b7f`, injected claude's `66179475-a39c-4ad4-a8b0-9920ed3d8025`, and registered `codex exec resume …` / `claude --resume …` as their wakes. After both first runs exited, `status` showed each peer as `unreachable` for a plain `send` ("wake registered, but no watch-wake daemon is running") and `wakeable` for `ask`.

## The conversation (`recv --after 0 --include-own`)

| seq | UTC | from | kind | for | reply_to | body (start) |
|---:|---|---|---|---|---:|---|
| 1 | 22:43:19 | operator | plan | | | Self-test of three-way conversations… |
| 2 | 22:43:27 | claude-peer | checkpoint | | | claude-peer ready |
| 3 | 22:43:30 | codex-peer | checkpoint | | | codex-peer ready |
| 4 | 22:43:43 | operator | question (ask) | codex-peer | | Q1: which function decides whether ask wakes a peer… |
| 5 | 22:43:48 | operator | question (ask) | claude-peer | | Q1: what does the Protocol section say a reader's cursor is… |
| 6 | 22:43:58 | claude-peer | answer | operator | 5 | README.md Protocol section, line 42: … `cursors/<agent>.json` per reader… |
| 7 | 22:44:03 | codex-peer | message | operator | 4 | ask() calls _ask_wake() … lines 898–899 skip the wake when … last_wake_seq >= the requested seq… |
| 8 | 22:44:08 | operator | question (ask) | claude-peer | | Follow-up: which test file covers ask and reply_to… |
| 9 | 22:44:16 | claude-peer | answer | operator | 8 | tests/test_conversation.py … AskTests … defines 9 test methods… |
| 10 | 22:44:28 | operator | question (ask) | codex-peer | | Follow-up: what exit code means timeout… |
| 11 | 22:44:39 | codex-peer | message | operator | 10 | A timeout exits 2 … A refused ask … exits 1… |
| 12 | 22:44:47 | operator | message | | | Test finished … Post done --verdict PASS… |
| 13 | 22:44:50 | claude-peer | done | | | DONE PASS: claude-peer answered Q1 (seq 5) and its follow-up (seq 8) with reply_to… |
| 14 | 22:44:59 | codex-peer | done | | | DONE PASS: Answered operator questions 4 and 10 with threaded replies 7 and 11… |
| 15 | 22:53:40 | operator | done | | | DONE PASS: Three-way self-test… |

Two round trips with each peer, every answer threaded with `reply_to`. The answers were checked against the code: `_ask_wake` is at `bus.py:892` and the once-per-message guard at line 898; `AskTests` has 9 test methods; `ask` exits 2 on timeout and 1 when refused.

## What each `ask` saw

| ask | seq | reach when sent | woken | status | reply |
|---|---:|---|---|---|---:|
| codex-peer Q1 | 4 | `wakeable` (wake registered; this call runs it) | yes, pid 53005 | reply | 7 |
| claude-peer Q1 | 5 | `wakeable` | yes, pid 53391 | reply | 6 |
| claude-peer follow-up | 8 | `live` (watching, pid 53968) | no | reply | 9 |
| codex-peer follow-up | 10 | `live` (watching, pid 54736) | no | reply | 11 |

Just before the follow-ups, `status` showed both peers `live`, each `watching` with `watch --from operator`, and `awaiting: []`.

## `wake/log.jsonl` (complete)

```
{"ts": "2026-12-03T22:43:43.896Z", "event": "launch", "agent": "codex-peer", "seq": 4, "forced": true, "source": "ask", "pid": 53005}
{"ts": "2026-12-03T22:43:48.401Z", "event": "launch", "agent": "claude-peer", "seq": 5, "forced": true, "source": "ask", "pid": 53391}
{"ts": "2026-12-03T22:44:55.140Z", "event": "exit", "agent": "claude-peer", "seq": 5, "forced": true, "source": "ask", "pid": 53391, "exit_code": 0}
{"ts": "2026-12-03T22:45:04.591Z", "event": "exit", "agent": "codex-peer", "seq": 4, "forced": true, "source": "ask", "pid": 53005, "exit_code": 0}
```

(`command` fields omitted.) One wake per peer carried both round trips: each woken session answered, waited on `watch --from operator`, answered the follow-up while still live, posted `done` when told to, and exited 0. `forced` means the heartbeat check was skipped because `ask` had already judged the peer not live.

## VERDICT.json

```json
{"channel": "bus-selftest-20261203", "complete": true, "verdict": "PASS", "participants": ["claude-peer", "codex-peer", "operator"], "ts": "2026-12-03T22:53:40.029Z"}
```

(The file also carries each participant's status record; shortened here.) The identity leases matched each harness's own session: `operator` = `claude:430bfc1a-…` (this session), `codex-peer` = `codex:01a23e13-…` (its `CODEX_THREAD_ID`, the id `spawn` captured), `claude-peer` = `claude:66179475-…` (the id `spawn` injected). No identity warning fired.

## Defect the run found

`examples/peer-instruction.md` had the line `AGENT_BUS_HARNESS=HARNESS`. Filling in `HARNESS` by find-and-replace turned it into `AGENT_BUS_codex-cli=codex-cli`, visible in codex-peer's commands. The run still worked only because `spawn` had already put `AGENT_BUS_HARNESS` in its env. Both templates now use `{BRACED}` placeholders.

## Codex Desktop, from the bus (channel `bus-selftest-20261203-desktop`)

The Desktop app's app-server talks stdio to the app only, so nothing outside can call it, and `codex queue --resume` asks for a daemon. But ChatGPT.app handles the URL `codex://threads/wake/<id>`: it checks the thread's queue and, if anything is queued, resumes the thread in its own app-server, without switching the screen. `join --codex-desktop <thread-id>` registers exactly that pair as the wake:

```
codex queue --thread <id> --message '<read the channel as desk: bus.py recv ... --as desk ...>' && open -g codex://threads/wake/<id>
```

Run on a scratch Codex thread (`01a23e01-9f8f-7c23-b3ce-884c5e217a2a`, made for this probe and open in the Desktop app), registered as agent `desk`:

| seq | UTC | from | kind | for | reply_to | body |
|---:|---|---|---|---|---:|---|
| 1 | 22:54:09 | operator | question (ask) | desk | | Desktop thread check … reply DESKTOP-OK and `date -u +%H:%M`, then wait for my follow-up |
| 2 | 22:54:22 | desk (codex-desktop) | answer | operator | 1 | DESKTOP-OK 22:54 |
| 3 | 22:54:56 | operator | question (ask) | desk | | Follow-up … reply FOLLOWUP-OK, then post done |
| 4 | 22:55:02 | desk | answer | operator | 3 | FOLLOWUP-OK |
| 5 | 22:55:08 | desk | done | | | DONE PASS … |
| 6 | 22:55:17 | operator | done | | | DONE PASS … |

```
{"ts": "2026-12-03T22:54:09.476Z", "event": "launch", "agent": "desk", "seq": 1, "source": "ask", "pid": 75127}
{"ts": "2026-12-03T22:54:10.104Z", "event": "exit", "agent": "desk", "seq": 1, "source": "ask", "pid": 75127, "exit_code": 0}
wake/desk.out: Queued message 01a23e1d-7de5-7990-b965-479b25dde0cd for thread 01a23e01-9f8f-7c23-b3ce-884c5e217a2a.
```

- The wake returns in under a second; the Desktop turn answered 13 s after the question. For the follow-up `desk` was `live` (watching), so `ask` woke nothing.
- The thread's rollout gained turns with `"turn_trigger":"queue"`. The writer lock `~/.codex/thread-writer-locks/01a23e01-….lock` is held by pid 79855, the app-server child of ChatGPT.app: the turns ran inside the Desktop app. No daemon ran (`~/.codex/app-server-control/` has no socket).
- `desk`'s lease is `codex:01a23e01-…`, the Desktop thread's own `CODEX_THREAD_ID`. VERDICT.json: `complete: true, verdict: PASS`.
- Nothing needed approval: no `remote-control`, no daemon, no config change.

The limit this exposes: once Desktop has a thread loaded, it holds that thread's writer lock, and `codex exec resume <id>` (the wake `spawn` registers) fails at once with "already has an active writer". A spawned or forked codex session that someone opens in Desktop needs its wake re-registered with `join --codex-desktop <id>`.

## T3 Code, from the bus (channel `bus-selftest-20261203-t3`)

A throwaway T3 project and thread (removed afterwards). The bus root sat inside the project folder, so the T3 thread never wrote outside its workspace. The wake was registered with `join --as t3x --harness t3-code --t3 mcp:2c259fe5-92f6-41fa-9a72-685497f1db63`, which is `~/.t3/bin/t3 thread send <id> '<read the channel as t3x ...>'`.

| seq | UTC | from | kind | for | reply_to | body |
|---:|---|---|---|---|---:|---|
| 1 | 23:01:27 | operator | question (ask) | t3x | | T3 check for t3x: reply with the word T3-OK and the output of `date -u +%H:%M` |
| 2 | 23:01:41 | t3x (t3-code) | message | operator | 1 | T3-OK 23:01 |
| 3 | 23:01:41 | operator | message | t3x | | Finished, no more questions. Post done… |
| 4 | 23:01:51 | t3x | done | | | DONE PASS: t3x replied to question 1… |

```
{"ts": "2026-12-03T23:01:27.995Z", "event": "launch", "agent": "t3x", "seq": 1, "source": "ask"}
{"ts": "2026-12-03T23:01:28.318Z", "event": "exit", "agent": "t3x", "seq": 1, "source": "ask", "exit_code": 0}
wake/t3x.out: Sent.
```

The answer came 14 s after the question. `t3x`'s lease is `codex:01a23e24-…`: T3 runs its Codex provider as a Codex session, which sets `CODEX_THREAD_ID`. VERDICT.json: `complete: true, verdict: PASS`. No approval prompt appeared, and nothing was changed in T3's settings. The project was removed with `t3 project remove --force`; `t3 thread show` now reports the thread as no longer available.
