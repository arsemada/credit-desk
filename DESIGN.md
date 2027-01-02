# System Design — Credit Desk Operator

The program that played the graded runs is `src/credit_desk`, started as `python -m credit_desk.relay`. Contract: `operator@1.1.0`. Graded Run 1 used the rule policy and the guardrails only. The optional LLM advisor was not configured, and Sim Hours recorded that the run used no model gateway.

## 1. Parts and their jobs

| Part | Job on the desk | Took part in Graded Run 1 |
|---|---|---|
| Relay worker | Receives each weekly tick and returns the answer | Yes |
| Operator session | Opens the desk, keeps weekly memory, writes `runs/<id>/` | Yes |
| Desk client | Calls the nine credit tools and unwraps `{ok, data.response}` | Yes |
| Rule policy | Reads records, proposes limits, outlooks, visits, security | Yes |
| Guardrail engine | Blocks a limit the desk may not give | Yes, as the last check |
| Optional LLM advisor | May propose limits if keys are set | No |

The relay uses two HTTP clients: one long-polls the inbox, the other sends the reply. A tick that arrives twice is answered from cache.

## 2. What each part sees, and what is kept out

**Rule policy — weekly context, kept small**

| Enters context | Source | Size kept |
|---|---|---|
| Funds, unallocated, cap, ten borrower rows | `credit_read_desk` | Current week only |
| File notes, sector, group, last year’s value | `credit_read_file` | One cached note per borrower |
| New statement rows | `credit_read_statement` | Weeks not already stored |
| Visit text | `credit_send_officer` | Two visits a week |
| Handbook and closed files | `credit_read_page` | Read once, then cached |
| Oil index | `market` page | Current week’s page |

Kept out of the policy: raw HTTP envelopes, bearer tokens, Langfuse keys, the full statement history after it has been summarised, and any other quarter’s borrower IDs.

**Guardrail engine**

Sees only the proposed limit, current drawn, current limit, funds, group members, and the tick key. It does not see file prose, visit notes, or outlooks. A refused move is logged and is not sent to the desk.

**Optional LLM advisor**

If enabled, it would see a compact JSON snapshot: week, funds, caps, market summary, and borrower memory. It would not see tokens or the raw tool log. Every proposal would still pass the guardrails. It did not run on the graded quarter.

**Relay and operator**

See Sim Hours session metadata and the tick id. They do not choose limits.

## 3. What the desk remembers

`SessionState` carries a promise or a doubt across weeks without keeping the whole history:

- last limit, drawn, peak drawn, opening limit
- weeks over limit, suppliers waiting, security, stopped flag
- cached file note and officer notes
- last trim week, so a school, coffee, or oil name is not cut twice
- harsh-step weeks
- outlooks already filed
- processed ticks, so a duplicate delivery is not worked twice

Memory is filled from tool results. It is not filled from an unverified guess.

## 4. Weekly path

1. Read the desk. On Week 1, reopen if the books are not ready.
2. On weeks 2, 6, and 10, file integer `chances` before slower reads.
3. Read pages, files, and new statement weeks.
4. Send at most two officers.
5. Propose limits from the rules.
6. Pass every proposal through funds, NBE SBB/87, and harsh-cut checks.
7. Send `credit_set_limit` with an integer limit and a reason.
8. Register security on at most one clearly failing name, never on Week 1.

`CD-END` reads the desk again and writes `session_summary.json`.

## 5. What the agent may not do alone

The operator may not raise a limit while unallocated funds are negative, breach the cap on that week’s desk page, cut below drawn without the harsh-cut rule, send a float limit, skip an outlook week, or work the same tick twice. Those refusals sit in `guardrails.py` and in the tests, outside any model.

A run or a test shows the checks: `tests/test_guardrails.py` stops an over-funds raise, an NBE group breach, and an unauthorised harsh cut, and it shows a duplicate tick executed once. Graded Run 1 logged 0 guardrail interventions; the tests are the evidence that a forbidden move would have been stopped.
