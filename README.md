# Debre Selam Bank — Credit Desk

TRP2 Week 4 operator for a ten-borrower overdraft desk. The program that played the graded runs is this repository’s `src/credit_desk` package, contract `operator@1.1.0`, started through the Sim Hours relay.

Graded Run 1 is recorded in [`runs/01a2d789-da2a-769c-bcd4-a7e0c94450b2`](runs/01a2d789-da2a-769c-bcd4-a7e0c94450b2). Score **42** (6 of 14 weekly cases). The run used the rule policy and the guardrails. It did not use a model gateway.

## Documents

| File | Purpose |
|---|---|
| [CREDIT_POLICY.md](CREDIT_POLICY.md) | How the desk decides who gets scarce money |
| [DESIGN.md](DESIGN.md) | Parts, context, memory, and what the agent may not do alone |
| [RESULTS.md](RESULTS.md) | Practice and graded scores, general-agent comparison, costliest decisions |
| [runs/README.md](runs/README.md) | Run index: link, version, score, and where the weekly evidence sits |

## What played the runs

| Piece | Role |
|---|---|
| `python -m credit_desk.relay` | Answered Sim Hours ticks for practice and graded runs |
| `credit_desk.policy` | Weekly reads, visits, limits, security, outlooks |
| `credit_desk.guardrails` | Funds, NBE SBB/87, harsh-cut, duplicate-tick checks |
| `credit_desk.desk_client` | Desk tools and payload unwrap |
| Optional LLM advisor | Present in code; **not used** on Graded Run 1 |

Stack: Python 3.11, FastAPI, Uvicorn, HTTPX, Pydantic, python-dotenv, Langfuse SDK v5 (optional). Tests use pytest.

Reused public pieces: Sim Hours `operator@1.1.0` contract, NBE SBB/87 exposure rule, Brier outlook scoring as specified in the brief. No third-party credit policy was copied.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Keep `.env` untracked. Fill only the keys you have:

- `SIMHOURS_RELAY_URL`, `SIMHOURS_RELAY_KEY` — relay transport
- `WEBHOOK_SIGNING_SECRET` — Standard Webhooks, if using the HTTP endpoint
- `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` — optional tracing
- `LLM_API_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` — optional advisor; leave blank to run rules only

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Last recorded result: **37 passed**.

## Start the operator

Relay, the path used for the graded runs:

```powershell
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe -m credit_desk.relay
```

Local HTTP / MCP on port 8010:

```powershell
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe -m uvicorn credit_desk.app:app --host 0.0.0.0 --port 8010
```

Health: `GET http://localhost:8010/health`

## Interim pack

[`interim/simhours/`](interim/simhours/) is the separate Week 4 interim assignment, *The Lender That Lost Track*. It is not the credit-desk operator.
