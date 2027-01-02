# Credit Desk — TRP2 Week 4

Autonomous credit-desk operator for **Debre Selam Bank** (TRP2 Week 4: *The Credit Desk*), plus the Interim Sim Hours reference pack for **Zema Device Credit** (*The Lender That Lost Track*).

The live contract is `operator@1.1.0`.

## Repository Map

- [CREDIT_POLICY.md](CREDIT_POLICY.md) — Credit policy, NBE SBB/87 exposure caps, trade-credit checks, security triggers, outlook calibration, and reversal conditions.
- [DESIGN.md](DESIGN.md) — `operator@1.1.0` interface, tick pipeline, weekly memory, rule policy, guardrails, and run artifacts.
- [RESULTS.md](RESULTS.md) — Practice and graded scores, Graded Run 1 book, costliest decisions, and before/after changes.
- [runs/](runs/) — Recorded simulation and evaluation run logs/artifacts.
- [interim/simhours/](interim/simhours/) — Interim assignment reference pack for Zema Device Credit (*The Lender That Lost Track*).
- `src/` — Operator implementation, deterministic guardrails, and utilities.
- `tests/` — Unit, contract, and policy regression tests. Last recorded result: 37 passed.

## Quickstart

### 1. Environment setup (Python 3.11+)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Fill in `.env` as needed (keep `.env` untracked — never commit real tokens or keys):
- `WEBHOOK_SIGNING_SECRET` — Standard Webhooks v1 secret (`whsec_...`) from Sim Hours (leave blank for local unsigned testing).
- `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` — optional Langfuse SDK v5 tracing (tracing disables cleanly when omitted).
- `LLM_API_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` — optional OpenAI-compatible advisor.
- `SIMHOURS_RELAY_URL`, `SIMHOURS_RELAY_KEY` — Sim Hours Relay transport for running behind NAT.

### 2. Run unit & contract tests
```powershell
.\.venv\Scripts\python.exe -m pytest
```

### 3. Start the operator
HTTP / MCP Streamable HTTP on port 8010:
```powershell
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe -m uvicorn credit_desk.app:app --host 0.0.0.0 --port 8010
```
- Local health check: `GET http://localhost:8010/health`
- Sim Hours MCP Streamable HTTP endpoint: `POST /mcp` (or `POST /`)

Relay mode (behind NAT):
```powershell
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe -m credit_desk.relay
```

### 4. Export a completed run trace from Langfuse
```powershell
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe -m credit_desk.export_trace <run_id> --wait-seconds 20
```
