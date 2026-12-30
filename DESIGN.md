# System Design — Credit Desk Operator

> **Status:** 2-page placeholder outline. Finalize schemas, prompts, and guardrail invariants once Practice opens and the Credit Desk handbook is available.

## 1. `operator@1.0.0` Interface
- **TODO:** Document exact input payload (weekly desk state, applications, active book, signals, available funds) and structured output contract (decisions, allocations, rationale, audit metadata).
- **TODO:** Define error handling, schema validation, and replayability expectations for run logging under `runs/`.

## 2. Orchestrator & Specialist Agents
- **Orchestrator:** Routes each weekly cycle, coordinates specialist evaluations, synthesizes candidate actions, and submits proposals through deterministic guardrails.
- **Specialist Agents (TODO: finalize roles):**
  - *Credit Underwriting / Ranking Agent* — evaluates borrower fundamentals and ranks opportunities.
  - *Counterparty & Trade-Credit Chain Agent* — inspects supplier/buyer linkages and group exposure.
  - *Portfolio & Risk Calibration Agent* — tracks book health, arrears signals, and macro/sector outlook.

## 3. Context Boundaries
- **TODO:** Define strict per-agent context windows (what each specialist may see vs. what is withheld to prevent prompt bloat, leakage, or anchoring bias).
- **TODO:** Specify structured handoff artifacts passed between specialists and the orchestrator.

## 4. Weekly Memory
- **TODO:** Define persistent cross-week state (prior decisions, watchlisted borrowers, pending trade-credit signals, realized outcomes, policy lessons) and compaction/retention rules.
- **TODO:** Ensure memory stays grounded in verifiable run facts rather than unverified hypotheses.

## 5. Deterministic Out-of-Model Guardrails
All model-proposed actions pass through non-LLM, code-enforced checks before execution:
- **Available Funds Guardrail:** Reject or trim approvals whose sum exceeds available liquidity/budget.
- **Single-Borrower & Group Limit Guardrail (NBE SBB/87):** Enforce hard caps across individual borrowers and connected groups before committing exposure.
- **Step-Size Guardrail:** Bound week-over-week changes in limits, approvals, or pricing to prevent sudden policy swings.
- **Idempotency Guardrail:** Deduplicate decisions by stable cycle/application keys so retries never double-disburse or double-post actions.

## 6. Verification & Testing Strategy
- **TODO:** Add unit tests under `tests/` covering each guardrail boundary condition, replay determinism, and regression fixtures from prior `runs/`.
