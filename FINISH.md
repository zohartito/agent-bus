# Finish pass — do not start over

Fable already built v0 in this repo and then the TUI died while a Codex ultra review was still running. You are the closer. Do not redesign. Do not rewrite `bus.py` / `mcp_server.py` unless a test or a concrete defect forces it.

## What is already here (uncommitted)

- `bus.py` — CLI + core (send / recv / watch / done / status / channels)
- `mcp_server.py` — stdio MCP
- `tests/test_bus.py` — 20 tests, last run green
- `examples/peer-instruction.md` — standing instruction for a peer harness
- `docs/proof-v0.md` — claimed live proof: Claude Code ↔ Codex CLI, VERDICT PASS
- `GOAL.md` / `AGENTS.md` / `README.md`

## Do this

1. Read `GOAL.md`, `AGENTS.md`, `bus.py`, `mcp_server.py`, `tests/test_bus.py`, `docs/proof-v0.md`.
2. Run `python3 -m unittest discover -s tests` and keep it green.
3. Close the review that never landed: find real defects (id claiming races, recv/de-dupe/cursor, DONE/VERDICT, MCP JSON-RPC stdout, CLI/env, path sandbox). Fix only those. Add a test for each real defect.
4. If `docs/proof-v0.md` overclaims, correct the doc. Do not fake a live run.
5. Leave a short status at the end: what you changed, tests, what is still open.
6. Do not `git commit` or `git push`. Do not rename this BridgeMind/BridgeSpace/BridgeSwarm/BridgeMCP. Do not add a hosted service.

Done when tests are green and you would actually use this mailbox between two harnesses.
