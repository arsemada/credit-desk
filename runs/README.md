# Run index

Program that played these runs: `src/credit_desk`, `operator@1.1.0`, started with `python -m credit_desk.relay`. Graded Run 1 used rules and guardrails only.

Each folder holds:

- `weekly_log.jsonl` — each week’s desk read, limit changes, visits, security, funds, unallocated
- `tool_log.jsonl` — every desk call, including outlook payloads
- `pages/` — handbook, closed files, and market text the desk actually read
- `session_summary.json` — valuation snapshot, when the run finished

Practice debrief links use `https://simhours.10academy.org/practice/runs/<run_id>`.

| Run | Run id | Score | Version | Folder |
|---|---|---|---|---|
| Practice 1 | `01a2d531…` | 0 | early relay, no unwrap | no local folder |
| Practice 2 | `01a2d5a8-8d8f-761b-8090-e149533f4f74` | 0 | unwrap missing | [open](01a2d5a8-8d8f-761b-8090-e149533f4f74) |
| Practice 3 | `01a2d5d3-8266-7068-a307-a8c5a0b7d3f1` | 7 | files read; outlook missed | [open](01a2d5d3-8266-7068-a307-a8c5a0b7d3f1) |
| Practice 4 | `01a2d686-76a8-7553-9a74-d222a4571e1c` | 0 | schema fixes in progress | [open](01a2d686-76a8-7553-9a74-d222a4571e1c) |
| Practice 5 | `01a2d6af-57ce-703e-861a-28b9f395583e` | 0 | schemas held; stressed names raised | [open](01a2d6af-57ce-703e-861a-28b9f395583e) |
| Practice 6 | `01a2d6f5-2e22-7061-a5c6-999db1d4f696` | 0 | wash-trade false positive | [open](01a2d6f5-2e22-7061-a5c6-999db1d4f696) |
| Practice 7 | `01a2d72e-7229-735b-8752-05ac2d216503` | 0 | Week 1 funds failed | [open](01a2d72e-7229-735b-8752-05ac2d216503) |
| Later practice | `01a2d756-8988-7119-9ce3-d27a1a6018fa` | 0 | Week 1 funds recovered | [open](01a2d756-8988-7119-9ce3-d27a1a6018fa) |
| Graded 1 | `01a2d789-da2a-769c-bcd4-a7e0c94450b2` | 42 | current rule policy | [open](01a2d789-da2a-769c-bcd4-a7e0c94450b2) |
| Graded 2 | `01a2d7cc-7140-773a-8f18-69719109227e` | pending | current rule policy | folder still writing |

## Graded Run 1 outlooks beside outcomes

Filed chances are in `01a2d789-da2a-769c-bcd4-a7e0c94450b2/session_summary.json` under `outlooks`. Stops: B01 week 8, B03 week 9, B02 week 15. Full comparison is in [RESULTS.md](../RESULTS.md).

## Check contract

[`check-run_id/`](check-run_id) is the local Check contract artifact, not a scored quarter.
