"""Unit tests for deterministic out-of-model Credit Desk guardrails."""

from __future__ import annotations

import asyncio
from typing import Any

from credit_desk.config import load_settings
from credit_desk.guardrails import GuardrailEngine
from credit_desk.models import (
    BorrowerMemory,
    DeliverRequest,
    LimitProposal,
    SessionState,
    StartSessionRequest,
)
from credit_desk.operator import CreditDeskOperator


class RecordingMockTransport:
    """In-memory Credit Desk tool mock that records every call."""

    def __init__(self, desk_payload: dict[str, Any]) -> None:
        self.desk_payload = desk_payload
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((tool_name, dict(arguments)))
        if tool_name in {"credit_open_desk", "credit_read_desk"}:
            return self.desk_payload
        if tool_name == "credit_read_page":
            return {"page": arguments.get("page"), "text": f"Mock {arguments.get('page')} content."}
        if tool_name == "credit_read_file":
            bid = arguments.get("borrower") or arguments.get("borrower_id")
            return {"borrower": bid, "owners": [], "suppliers": [], "buyers": []}
        if tool_name == "credit_read_statement":
            bid = arguments.get("borrower") or arguments.get("borrower_id")
            return {
                "borrower": bid,
                "from_week": arguments.get("from_week"),
                "to_week": arguments.get("to_week"),
                "summary": "steady cash flows",
            }
        if tool_name == "credit_send_officer":
            bid = arguments.get("borrower") or arguments.get("borrower_id")
            return {"borrower": bid, "finding": "operations normal"}
        if tool_name == "credit_set_limit":
            return {"ok": True, **arguments}
        if tool_name == "credit_file_outlook":
            return {"ok": True, **arguments}
        return {"ok": True}


def _make_session(
    *,
    total_funds: float = 1_000_000.0,
    single_borrower_cap: float | None = 500_000.0,
    group_cap: float | None = 600_000.0,
) -> SessionState:
    return SessionState(
        session_id="sess-guard-1",
        run_id="run-guard-1",
        tool_base_url="https://mock.local/mcp",
        mode="practice",
        total_funds=total_funds,
        single_borrower_cap=single_borrower_cap,
        group_cap=group_cap,
        borrowers={
            "B1": BorrowerMemory(
                borrower_id="B1",
                name="Abay Mills",
                group_id="G-NORTH",
                owners=["Dawit T."],
                limit=300_000.0,
                drawn=250_000.0,
            ),
            "B2": BorrowerMemory(
                borrower_id="B2",
                name="Abay Transport",
                group_id="G-NORTH",
                owners=["Dawit T."],
                limit=250_000.0,
                drawn=200_000.0,
            ),
            "B3": BorrowerMemory(
                borrower_id="B3",
                name="Zema Foods",
                group_id=None,
                owners=["Sara M."],
                limit=350_000.0,
                drawn=300_000.0,
            ),
        },
    )


def test_funds_cap_caps_over_budget_raise() -> None:
    # Current committed sum(max(limit, drawn)) = 300k + 250k + 350k = 900k vs total_funds = 1,000k (100k headroom)
    session = _make_session(total_funds=1_000_000.0, single_borrower_cap=900_000.0, group_cap=900_000.0)
    engine = GuardrailEngine(allow_funds_capping=True)

    result = engine.evaluate_limit_change(
        session=session,
        proposal=LimitProposal(borrower_id="B3", new_limit=550_000.0, reason="expansion"),
    )

    assert result.allowed is True
    assert result.check_refused is True
    assert result.effective_limit == 450_000.0  # 350k + 100k remaining headroom
    funds_decision = [d for d in result.decisions if d.guardrail == "funds_cap"][0]
    assert funds_decision.check_refused is True
    assert "total_funds" in funds_decision.reason


def test_funds_cap_refuses_when_capping_disabled_or_no_headroom() -> None:
    # Already fully committed (900k committed vs 900k total_funds)
    session = _make_session(total_funds=900_000.0, single_borrower_cap=900_000.0, group_cap=900_000.0)
    engine = GuardrailEngine(allow_funds_capping=True)

    result = engine.evaluate_limit_change(
        session=session,
        proposal=LimitProposal(borrower_id="B3", new_limit=400_000.0, reason="raise with zero headroom"),
    )

    assert result.allowed is False
    assert result.check_refused is True
    assert result.effective_limit is None
    assert result.decisions[-1].guardrail == "funds_cap"


def test_group_exposure_cap_blocks_nbe_sbb87_breach_by_group_id() -> None:
    # G-NORTH currently has B1 (300k) + B2 (250k) = 550k vs group_cap = 600k
    session = _make_session(total_funds=2_000_000.0, single_borrower_cap=500_000.0, group_cap=600_000.0)
    engine = GuardrailEngine()

    result = engine.evaluate_limit_change(
        session=session,
        proposal=LimitProposal(borrower_id="B1", new_limit=400_000.0, reason="would push G-NORTH to 650k"),
    )

    assert result.allowed is False
    assert result.check_refused is True
    group_dec = [d for d in result.decisions if d.guardrail == "nbe_sbb87_group_cap"][0]
    assert group_dec.check_refused is True
    assert set(group_dec.details["member_ids"]) == {"B1", "B2"}
    assert group_dec.details["projected_group_exposure"] == 650_000.0


def test_group_exposure_cap_detects_shared_owners_even_without_group_id() -> None:
    session = _make_session(total_funds=2_000_000.0, single_borrower_cap=500_000.0, group_cap=600_000.0)
    # Remove group_id so connection relies purely on shared beneficial owner
    session.borrowers["B1"].group_id = None
    session.borrowers["B2"].group_id = None
    engine = GuardrailEngine()

    result = engine.evaluate_limit_change(
        session=session,
        proposal=LimitProposal(borrower_id="B2", new_limit=350_000.0, reason="shared owner breach"),
    )

    assert result.allowed is False
    assert result.check_refused is True
    assert any(d.guardrail == "nbe_sbb87_group_cap" and d.check_refused for d in result.decisions)


def test_harsh_cut_guard_blocks_unauthorized_cut_below_drawn_and_over_3pct() -> None:
    # B1: old_limit=300k, drawn=250k, 3% threshold = 291k
    session = _make_session()
    engine = GuardrailEngine()

    blocked = engine.evaluate_limit_change(
        session=session,
        proposal=LimitProposal(borrower_id="B1", new_limit=200_000.0, reason="sudden cut"),
    )
    assert blocked.allowed is False
    assert blocked.check_refused is True
    assert blocked.decisions[0].guardrail == "step_size_harsh_cut"

    # Authorized distress cut should be permitted
    authorized = engine.evaluate_limit_change(
        session=session,
        proposal=LimitProposal(
            borrower_id="B1",
            new_limit=200_000.0,
            reason="confirmed insolvency",
            distress_authorized=True,
            distress_reason="officer verified plant closure",
        ),
    )
    assert authorized.allowed is True
    assert authorized.check_refused is False
    assert authorized.effective_limit == 200_000.0

    # Cut above drawn (260k >= 250k) is NOT below drawn, so permitted even if >3%
    above_drawn = engine.evaluate_limit_change(
        session=session,
        proposal=LimitProposal(borrower_id="B1", new_limit=260_000.0, reason="trim unused headroom"),
    )
    assert above_drawn.allowed is True
    assert above_drawn.check_refused is False


def test_idempotency_executes_duplicate_deliver_tick_only_once(tmp_path) -> None:
    desk_payload = {
        "week": 2,
        "total_funds": 1_000_000.0,
        "single_borrower_cap": 500_000.0,
        "group_cap": 700_000.0,
        "borrowers": [
            {"borrower_id": "B1", "name": "Abay Mills", "limit": 300_000.0, "drawn": 200_000.0, "status": "active"},
        ],
    }
    mock = RecordingMockTransport(desk_payload)
    settings = load_settings()
    settings = settings.__class__(**{**settings.__dict__, "runs_dir": tmp_path})
    operator = CreditDeskOperator(settings=settings, transport_factory=lambda _s: mock)

    async def _run():
        await operator.start_session(
            StartSessionRequest(
                session_id="sess-idem",
                run_id="run-idem",
                tool_base_url="https://mock.local/mcp",
                token="secret-token-never-logged",
                mode="practice",
            )
        )
        req = DeliverRequest(
            session_id="sess-idem",
            tick_id="week-2-tick",
            week=2,
            payload={
                "limit_proposals": [
                    {"borrower_id": "B1", "new_limit": 350_000.0, "reason": "strong Q1 cash flow"}
                ]
            },
        )
        first = await operator.deliver(req)
        second = await operator.deliver(req)
        return first, second

    first, second = asyncio.run(_run())

    assert first.status == "handled"
    assert second.status == "handled"
    assert first.event_id == "week-2-tick"
    assert second.event_id == "week-2-tick"
    assert second.summary == first.summary
    assert operator.sessions["sess-idem"].processed_ticks["week-2-tick"].cached is False

    # Mutating tools must have been called EXACTLY once despite duplicate deliver
    set_limit_calls = [c for c in mock.calls if c[0] == "credit_set_limit"]
    outlook_calls = [c for c in mock.calls if c[0] == "credit_file_outlook"]
    officer_calls = [c for c in mock.calls if c[0] == "credit_send_officer"]
    assert len(set_limit_calls) == 1
    assert set_limit_calls[0][1]["limit"] == 350_000
    assert type(set_limit_calls[0][1]["limit"]) is int
    assert set_limit_calls[0][1]["borrower"] == "B1"
    assert len(outlook_calls) == 1
    assert len(officer_calls) == 1
