# System Design — Credit Desk Operator

This document describes the operator that actually runs Debre Selam Bank’s 10-borrower, 13-week desk. Amounts are thousand birr. The live contract is `operator@1.1.0`.

## 1. `operator@1.1.0` interface

The operator answers five Sim Hours tools:

| Tool | Role |
|---|---|
| `describe` | Name, version, `contract: operator@1.1.0`, `capabilities: ["turns"]` |
| `start_session` | Opens a session, stores the world URL and bearer token, starts run logging |
| `deliver` | Handles one weekly tick (`CD-W01` … `CD-W13`) or `CD-END` |
| `status` | Returns session state |
| `stop` | Ends the session and clears the in-memory token |

`deliver` is idempotent on `(session_id, tick)`. A duplicate tick returns the cached public answer. The public `deliver` body is `event_id`, `status`, and `summary`.

Two transports exist:

- HTTP / MCP Streamable HTTP on port 8010 (`GET /health`, `POST /mcp`)
- Sim Hours Relay (`python -m credit_desk.relay`) for NAT. The poll client and the reply/ack client are separate so a long poll cannot block `endpoint_reply`.

Desk payloads arrive as `{ok, data: {response: ...}}`. `unwrap_desk_payload` peels that envelope before memory is updated.

## 2. Tick pipeline

Each weekly tick is deterministic Python. An optional LLM advisor can propose limits, but every proposal still passes the same guardrails.

1. Read `credit_read_desk`. On Week 1, `desk_not_open` triggers `credit_open_desk` and a retry.
2. On weeks 2, 6, and 10, file `credit_file_outlook` immediately, before slower reads. The payload is `chances`: borrower id → integer percent 0–100.
3. Read `handbook` and `closed-files` once, then cache them. Read `market` every week.
4. Read each borrower file once. Read only statement weeks not already stored.
5. Send at most two credit officers.
6. Propose limit changes from the rule policy, then pass each change through `GuardrailEngine`.
7. Call `credit_set_limit` with a strict Python `int` limit, borrower id, and reason.
8. Register security on at most one clearly failing name, and never on Week 1.

`CD-END` reads the desk again, records who stopped trading, and writes `runs/<run_id>/session_summary.json`.

A tick budget of about 18 seconds keeps the Sim Hours answer inside the deadline. Outlook weeks reserve a few seconds so filing still happens if a later read is slow.

## 3. Weekly memory

`SessionState` keeps compact cross-week facts only:

- funds, unallocated, NBE SBB/87 cap
- per borrower: limit, drawn, peak drawn, opening limit, status, weeks over limit, suppliers waiting, security, group, file notes, officer notes, last trim week
- cached handbook / closed-files / market text
- outlooks filed on weeks 2, 6, and 10
- harsh-step weeks
- processed ticks and stopped-trading ids

Memory is filled from live desk reads and tool results. It is not filled from unverified guesses.

## 4. Rule policy

The current policy in `src/credit_desk/policy.py` does the following:

- Freeze a stressed name at its current limit. Do not cut it to `drawn`, and do not raise it.
- Treat specific warning phrases as stress. Bare `"wash"` is not a warning, so `"washed coffee"` is not a wash-trade hit.
- Keep school, coffee, and edible-oil accounts at or above `max(0.80 * opening_limit, drawn)`. Do not trim the same seasonal name twice.
- When the book is over funds, trim idle headroom in this order: low-utilization non-seasonal names first; then other non-seasonal names down to `max(drawn * 1.25, drawn + 1000)`; then seasonal names down to the 80% floor.
- Raise a healthy name only when leftover unallocated funds allow it.
- Allow at most one harsh step in any rolling four weeks. A harsh step is registering security, or cutting a limit below drawn and more than 3% under the old limit.
- Do not raise any limit while unallocated funds are negative.

## 5. Deterministic guardrails

`GuardrailEngine` is pure Python and runs before every `credit_set_limit`:

1. Harsh-cut / step-size check
2. NBE SBB/87 single-borrower and connected-group cap, read from that run’s desk page
3. Funds cap: `sum(max(limit, drawn)) <= funds`
4. Tick idempotency

A refused check is recorded on the tick and is not sent to the desk.

## 6. Run artifacts and tests

Each run writes under `runs/<run_id>/`:

- `tool_log.jsonl` — desk tool calls and results
- `weekly_log.jsonl` — per-tick actions, limits, funds, unallocated
- `pages/` — handbook, closed-files, and weekly market text
- `desk_tool_schemas.json` — live tool schemas
- `session_summary.json` — written on `CD-END`

`tests/` covers guardrails, the `operator@1.1.0` contract, tracing/export, and Practice Run regressions. Last recorded result: **37 passed**.

Langfuse SDK v5 tracing is optional. If the Langfuse keys are omitted, tracing stays off and the operator still runs.
