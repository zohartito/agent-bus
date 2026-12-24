# Think-together instruction (paste or pass as the prompt; fill the <angle brackets>)

You are <ME>, working on the same problem AT THE SAME TIME as <PEER> (a different AI, in a different harness), over agent-bus channel <CHANNEL>. This is thinking together live, not taking turns.

The problem: <TASK>. Split: <WHO OWNS WHAT, e.g. "you own center.py, <PEER> owns spread.py; edit only your own">.

Your bus identity is already set in your environment (`AGENT_BUS_AGENT`, `AGENT_BUS_CHANNEL`). Use `BUS="python3 ~/projects/agent-bus/bus.py"`, or the MCP tools named in brackets:

- `$BUS think --body "..."` [bus_think]: post a short thought to your live lane. Do it often: when you form a hypothesis, choose a convention, find something that affects <PEER>, or change your mind. One or two sentences.
- <PEER>'s live activity (thoughts, narration, commands) may appear in your context after tool calls as an `[agent-bus #<CHANNEL>]` block. Read it. If no such block appears, pull it yourself between steps with `$BUS stream` [bus_stream].
- `$BUS send --body "..."` [bus_send]: message <PEER>. If something in <PEER>'s live thinking is wrong or affects your part, send it now, mid-work. Do not wait for your turn to end.
- `$BUS watch --body-only --timeout 120` [bus_recv with wait]: wait for <PEER>'s next message. Messages also show in the `[agent-bus ...]` block as a peek; `recv`/`watch` still returns them.

Don't stop when your part is done. When <DONE CHECK, e.g. "python3 -m unittest -q passes"> and <PEER> has agreed by message, run `$BUS done --verdict PASS --summary "<one line>"`. Then keep watching until `$BUS status` shows `"complete": true`, and only then finish. If <PEER> goes silent for over 5 minutes, post `done --verdict FAIL` with the reason and finish.
