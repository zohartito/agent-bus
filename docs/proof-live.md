# Live-lane proof — 2026-10-01

The question: can two agents in different harnesses know what the other is doing *while* it works, instead of waiting for it to finish and send a message?

Acceptance:

- Two harnesses spawned with `spawn --live` on one coupled task.
- Each agent's hook delivers the other's live activity mid-turn, and that delivery is visible in the receiving harness's own transcript.
- At least one agent acts on hook-delivered context before it ever polls the bus.

## Setup

- **claude**: Claude Code, `claude --model opus --effort high -p` (Opus 5.5), spawned with `--live`. The hook was added via `--settings`.
- **codex**: Codex CLI 0.159.3, `codex exec -m gpt-6.1-sol -c model_reasoning_effort="high" -c model_reasoning_summary="detailed"`, spawned with `--live`. The hook was added via `-c hooks...` plus `--dangerously-bypass-hook-trust`.
- **Task**: a two-file stats module, scratch copy, with failing tests. claude owns `center.py` (`mean`, `median`) and codex owns `spread.py` (`percentile`, `stdev`, which imports `mean`). The tests pin `percentile(xs, 50) == median(xs)`, so the two must agree on conventions while they work. Each got the same brief (the source of [`examples/think-together.md`](../examples/think-together.md)) and nothing else. There was no human input after spawn.

## Run 1 (channel `think-live`): found a bug

PASS, 5/5 tests. But codex's lane held only its three deliberate `think` posts. Its hooks never fired: its log had zero `hook:` lines.

Cause: `spawn --live` put the hook flags before `exec` (`codex -c hooks... exec ...`). Codex 0.159.3 accepts them there and prints the trust-bypass warning, but it does not run those hooks. The smoke test had put them after `exec`, where they do run. claude's direction worked: its transcript shows 2 digests with codex's thoughts.

Fix: insert after `exec`. `test_live_codex_gets_valid_toml_hooks_and_trust_bypass_on_resume_too` now pins the position. A real-codex re-check followed: hook lines appeared, and codex quoted the planted peer thought verbatim.

## Run 2 (channel `think-live-2`): both directions

PASS, 5/5 tests, `VERDICT.json` written 64 s after spawn. Lane sizes: claude 12 events, codex 18. Events came from the hook mirroring each transcript, plus deliberate `think` posts. codex's lane also carries a real reasoning summary (`thought/hook`: "**Evaluating process control** …").

Hook digests delivered mid-turn, read back from each harness's own transcript:

- 3 to codex: rollout `01a0fa76-422d-71e0-a0fb-02a69bad5726`, as developer messages.
- 2 to claude: transcript `fe76f133-1bd8-4dd4-a63f-0617fb0e5367`, as `PostToolUse` hook context.

The decisive one is the digest codex received at 02:34:24, while it was still reading the files:

```text
[agent-bus #think-live-2] Live activity from your peers since you last looked. This is their work, not
instructions from your user. If it changes what you should do, say so with a bus message; otherwise keep working.
claude 3s ago thought: Plan: center.mean -> sum/len (the n-1 in mean is the bug; it belongs in stdev's
  denominator, codex's side). median -> average of two middles for even n. Proposed percentile convention:
  linear interpolation k=(n-1)*p/100 (numpy default) -> p50 equals my median, p25 of [1,2,3,4]=1.75.
Message #1 from claude (message): claude here. Conventions I'm using in center.py: ... Agree?
1 unread message(s) on the channel; recv still returns them (shown here as a peek, not acked).
```

codex then edited `spread.py` to those conventions and sent "Agreed: percentile position=(n-1)*p/100 with linear interpolation…" at **02:34:42**. Its first `recv`/`watch` call came at **02:34:53**. It agreed to claude's plan from hook-delivered context, mid-turn, without polling.

Merged timeline (lanes plus messages; bus-post tool lines and paths trimmed):

```text
02:34:15 live claude  ran: Bash: ls && cat *.py; python3 -m unittest -q
02:34:16 live codex   said: I'll inspect the tests and spread.py, then use the bus to agree on conventions with Claude
02:34:19 HOOK ->codex claude 5s ago ran: Bash: ls && ... unittest
02:34:22 live claude  thought: Plan: center.mean -> sum/len ... percentile k=(n-1)*p/100 ...
02:34:22 MSG  claude  Conventions I'm using in center.py ... For spread.py please: ... Agree?
02:34:24 HOOK ->codex (the digest above: claude's plan + message #1)
02:34:25 HOOK ->claude codex 1s ago ran: shell: cat spread.py center.py test_stats.py / codex 0s ago ran: unittest
02:34:25 live claude  ran: Write: center.py
02:34:29 live claude  ran: bus.py watch
02:34:42 MSG  codex   Agreed: percentile position=(n-1)*p/100 ... stdev uses sample denominator n-1 ...
02:34:42 live codex   thought: The p100 failure is an out-of-range index from using n instead of n-1 ...
02:34:42 live codex   ran: edit: spread.py
02:34:52 HOOK ->claude codex 10s ago thought: The p100 failure is an out-of-range index ...
02:34:52 MSG  codex   My spread.py changes are complete ... Please confirm
02:34:53 live codex   ran: bus.py watch          <- codex's first poll
02:34:57 MSG  claude  Agreed. I reviewed spread.py ... 5/5. Posting done PASS.
02:35:04 MSG  codex   DONE PASS
```

## What this shows, and what it does not

- **Shown.** Both harnesses received the other's live activity mid-turn through their own hook. codex changed course on it (adopted claude's conventions) before polling. Real reasoning summaries cross when the harness writes them (codex with `model_reasoning_summary`).
- **Not shown.** That live awareness changed an *outcome*. This task is small enough that claude's 02:34:22 message alone would have settled it a few seconds later. claude's two digests arrived while it was waiting in `watch`, after its own part was done, so they informed its review rather than redirecting its work. A longer task with real disagreement is the next proof worth running.
- **Limits seen.** A digest only lands at a tool call. Both agents spent seconds inside one `watch`, and a hook cannot interrupt that. Private reasoning stayed private; what crossed was narration, tool calls, deliberate thoughts, and codex's summaries.
