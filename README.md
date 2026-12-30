# Credit Desk — TRP2 Week 4

Autonomous credit-desk agent and policy repository for **Debre Selam Bank** (TRP2 Week 4: *The Credit Desk*), plus the Interim Sim Hours reference pack for **Zema Device Credit** (*The Lender That Lost Track*).

## Repository Map

- [CREDIT_POLICY.md](CREDIT_POLICY.md) — Credit policy, NBE SBB/87 exposure caps, trade-credit checks, security triggers, outlook calibration, and reversal conditions *(TODO: populate when Practice opens)*.
- [DESIGN.md](DESIGN.md) — System architecture (`operator@1.0.0`, orchestrator + specialist agents, context boundaries, weekly memory, deterministic guardrails) *(TODO: populate when Practice opens)*.
- [RESULTS.md](RESULTS.md) — Evaluation summary, 28-score quarter comparison, costliest decisions, and before/after run links *(TODO: populate after runs)*.
- [runs/](runs/) — Recorded simulation and evaluation run logs/artifacts.
- [interim/simhours/](interim/simhours/) — Interim assignment reference pack for Zema Device Credit (*The Lender That Lost Track*).
- `src/` — Operator agent implementation, deterministic guardrails, and utilities.
- `tests/` — Unit and policy/guardrail regression tests.

## Quickstart

> TODO: Add Python environment setup, test runner (`pytest`), and `operator@1.0.0` invocation instructions once the Practice handbook and closed files open.
