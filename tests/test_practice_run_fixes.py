"""Regression tests for Practice Run 1 desk-tool, session-wait, and relay fixes."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from credit_desk.config import load_settings
from credit_desk.desk_client import (
    CreditDeskToolClient,
    as_limit_int,
    build_outlook_arguments,
    build_set_limit_arguments,
    statement_week_chunks,
    unwrap_desk_payload,
)
from credit_desk.guardrails import GuardrailEngine
from credit_desk.models import BorrowerMemory, DeliverRequest, SessionState, StartSessionRequest
from credit_desk.operator import CreditDeskOperator
from credit_desk.policy import CreditDeskPolicy, update_memory_from_desk
from credit_desk.relay import create_relay_transports
from credit_desk.run_log import raw_page_text


class RecordingDesk:
    def __init__(self, *, set_limit_result: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.set_limit_result = set_limit_result
        self.limit = 300_000.0

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((tool_name, dict(arguments)))
        if tool_name in {"credit_open_desk", "credit_read_desk"}:
            return {
                "week": 2,
                "total_funds": 1_000_000.0,
                "single_borrower_cap": 500_000.0,
                "group_cap": 700_000.0,
                "borrowers": [
                    {
                        "borrower": "B1",
                        "name": "Abay Mills",
                        "limit": self.limit,
                        "drawn": 200_000.0,
                        "status": "active",
                    }
                ],
            }
        if tool_name == "credit_read_page":
            page = arguments.get("page")
            return {"page": page, "text": f"FULL RAW PAGE TEXT FOR {page}"}
        if tool_name == "credit_read_file":
            return {"borrower": arguments.get("borrower"), "owners": ["Dawit T."], "suppliers": [], "buyers": []}
        if tool_name == "credit_read_statement":
            return {
                "borrower": arguments.get("borrower"),
                "from_week": arguments.get("from_week"),
                "to_week": arguments.get("to_week"),
                "summary": "steady",
            }
        if tool_name == "credit_send_officer":
            return {"ok": True, "borrower": arguments.get("borrower")}
        if tool_name == "credit_set_limit":
            if self.set_limit_result is not None:
                return dict(self.set_limit_result)
            self.limit = float(arguments["limit"])
            return {"ok": True, **arguments}
        if tool_name == "credit_file_outlook":
            return {"ok": True, **arguments}
        return {"ok": True}


def _settings(tmp_path: Path):
    base = load_settings()
    return base.__class__(**{**base.__dict__, "runs_dir": tmp_path})


def test_statement_week_chunks_never_exceed_eight_weeks() -> None:
    assert statement_week_chunks(1, 8) == [(1, 8)]
    assert statement_week_chunks(1, 9) == [(1, 8), (9, 9)]
    assert statement_week_chunks(1, 13) == [(1, 8), (9, 13)]
    for start, end in statement_week_chunks(1, 13):
        assert end - start + 1 <= 8


def test_credit_read_statement_sends_required_args_and_chunks(tmp_path) -> None:
    mock = RecordingDesk()
    client = CreditDeskToolClient(mock)

    async def _run():
        return await client.credit_read_statement("B04", from_week=1, to_week=13)

    result = asyncio.run(_run())
    stmt_calls = [args for name, args in mock.calls if name == "credit_read_statement"]
    assert stmt_calls == [
        {"borrower": "B04", "from_week": 1, "to_week": 8},
        {"borrower": "B04", "from_week": 9, "to_week": 13},
    ]
    assert result["chunks"]


def test_over_the_desk_funds_does_not_mutate_recorded_limit(tmp_path) -> None:
    mock = RecordingDesk(set_limit_result={"ok": False, "status": "over_the_desk_funds"})
    operator = CreditDeskOperator(settings=_settings(tmp_path), transport_factory=lambda _s: mock)

    async def _run():
        await operator.start_session(
            StartSessionRequest(
                session_id="sess-funds",
                run_id="run-funds",
                tool_base_url="https://mock.local/mcp",
                token="secret-token-never-logged",
            )
        )
        await operator.deliver(
            DeliverRequest(
                session_id="sess-funds",
                tick_id="CD-W02",
                week=2,
                payload={
                    "limit_proposals": [
                        {"borrower_id": "B1", "new_limit": 350_000.0, "reason": "raise"}
                    ]
                },
            )
        )

    asyncio.run(_run())
    session = operator.sessions["sess-funds"]
    assert session.borrowers["B1"].limit == 300_000.0
    tick = session.processed_ticks["CD-W02"]
    refused = [a for a in tick.actions_taken if a.tool == "credit_set_limit"]
    assert refused and refused[0].ok is False
    weekly = (tmp_path / "run-funds" / "weekly_log.jsonl").read_text(encoding="utf-8")
    assert "350000" not in weekly or '"B1": 300000' in weekly or '"B1": 300000.0' in weekly
    assert session.borrowers["B1"].limit == 300_000.0


def test_early_deliver_waits_for_start_session(tmp_path) -> None:
    mock = RecordingDesk()
    operator = CreditDeskOperator(settings=_settings(tmp_path), transport_factory=lambda _s: mock)

    async def _run():
        async def _delayed_start():
            await asyncio.sleep(0.25)
            await operator.start_session(
                StartSessionRequest(
                    session_id="sess-early",
                    run_id="run-early",
                    tool_base_url="https://mock.local/mcp",
                    token="secret-token-never-logged",
                )
            )

        deliver_task = asyncio.create_task(
            operator.deliver(
                DeliverRequest(session_id="sess-early", tick_id="CD-W01", week=1, kind="week_tick")
            )
        )
        start_task = asyncio.create_task(_delayed_start())
        response = await deliver_task
        await start_task
        return response

    response = asyncio.run(_run())
    assert response.status == "handled"
    assert "No active session" not in response.summary
    assert any(name == "credit_read_desk" for name, _ in mock.calls)
    pages = tmp_path / "run-early" / "pages"
    assert (pages / "handbook.txt").read_text(encoding="utf-8") == "FULL RAW PAGE TEXT FOR handbook"
    assert (pages / "closed-files.txt").read_text(encoding="utf-8") == "FULL RAW PAGE TEXT FOR closed-files"
    assert (pages / "market.txt").read_text(encoding="utf-8") == "FULL RAW PAGE TEXT FOR market"


def test_separate_relay_clients_reply_without_waiting_on_poll() -> None:
    poll, reply = create_relay_transports(base_url="https://simhours.example/api/mcp/relay", token="relay-key")
    assert poll is not reply
    source = Path(__file__).resolve().parents[1] / "src" / "credit_desk" / "relay.py"
    text = source.read_text(encoding="utf-8")
    assert "poll_relay.call_tool(\"endpoint_inbox_next\"" in text
    assert "reply_relay.call_tool(\"endpoint_inbox_ack\"" in text
    assert "reply_relay," in text
    assert '"endpoint_reply"' in text
    assert "poll_relay.call_tool(\"endpoint_reply\"" not in text
    assert "pending_replies" in text
    assert "asyncio.create_task(handle_item(item))" in text
    assert "await _reset_transport(reply_relay)" not in text.split("Relay connection failed")[-1]

    class SlowPoll:
        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
            self.started.set()
            await self.release.wait()
            return {"item": None}

    class FastReply:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
            self.calls.append(tool_name)
            return {"status": "accepted"}

    async def _run() -> float:
        slow = SlowPoll()
        fast = FastReply()
        poll_task = asyncio.create_task(slow.call_tool("endpoint_inbox_next", {"wait_s": 20}))
        await slow.started.wait()
        t0 = time.monotonic()
        await fast.call_tool("endpoint_reply", {"message_id": "m1", "output": {"ok": True}})
        elapsed = time.monotonic() - t0
        slow.release.set()
        await poll_task
        assert fast.calls == ["endpoint_reply"]
        return elapsed

    elapsed = asyncio.run(_run())
    assert elapsed < 0.5


def test_unwrap_live_simhours_envelope_populates_borrowers_and_pages() -> None:
    envelope = {
        "ok": True,
        "data": {
            "status": "ok",
            "response": {
                "week": 1,
                "funds": 57183,
                "one_borrower_or_group_limit": 16054,
                "borrowers": [
                    {
                        "id": "B01",
                        "name": "Zewdu Trading",
                        "sector": "School supplies",
                        "limit": 5838,
                        "drawn": 1264,
                        "group": "",
                        "security": "none",
                        "status": "trading",
                    },
                    {
                        "id": "B06",
                        "name": "Alemu and Sons",
                        "limit": 7200,
                        "drawn": 6129,
                        "group": "Alemayehu family",
                        "status": "trading",
                    },
                ],
            },
        },
    }
    inner = unwrap_desk_payload(envelope)
    assert inner["week"] == 1
    session = SessionState(session_id="s", run_id="r", tool_base_url="https://mock.local/mcp")
    update_memory_from_desk(session, envelope)
    assert set(session.borrowers) == {"B01", "B06"}
    assert session.total_funds == 57183
    assert session.single_borrower_cap == 16054
    assert session.borrowers["B06"].group_id == "Alemayehu family"
    page = {
        "ok": True,
        "data": {"response": {"text": "CREDIT DESK HANDBOOK\nFunds rule"}},
    }
    assert raw_page_text(page).startswith("CREDIT DESK HANDBOOK")


def test_statements_are_read_incrementally_after_week_one(tmp_path) -> None:
    mock = RecordingDesk()
    operator = CreditDeskOperator(settings=_settings(tmp_path), transport_factory=lambda _s: mock)

    async def _run():
        await operator.start_session(
            StartSessionRequest(
                session_id="sess-inc",
                run_id="run-inc",
                tool_base_url="https://mock.local/mcp",
                token="secret-token-never-logged",
            )
        )
        await operator.deliver(DeliverRequest(session_id="sess-inc", tick_id="CD-W01", week=1))
        mock.limit = mock.limit  # keep mock book stable
        await operator.deliver(DeliverRequest(session_id="sess-inc", tick_id="CD-W02", week=2))

    asyncio.run(_run())
    stmt_calls = [args for name, args in mock.calls if name == "credit_read_statement"]
    assert {"borrower": "B1", "from_week": 1, "to_week": 1} in stmt_calls
    assert {"borrower": "B1", "from_week": 2, "to_week": 2} in stmt_calls
    assert {"borrower": "B1", "from_week": 1, "to_week": 2} not in stmt_calls
    file_calls = [args for name, args in mock.calls if name == "credit_read_file"]
    assert len(file_calls) == 1


def test_transport_error_does_not_drop_the_deliver_reply(tmp_path) -> None:
    class FlakyDesk(RecordingDesk):
        async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
            if tool_name == "credit_read_statement":
                raise RuntimeError("ReadError")
            return await super().call_tool(tool_name, arguments)

    mock = FlakyDesk()
    operator = CreditDeskOperator(settings=_settings(tmp_path), transport_factory=lambda _s: mock)

    async def _run():
        await operator.start_session(
            StartSessionRequest(
                session_id="sess-flaky",
                run_id="run-flaky",
                tool_base_url="https://mock.local/mcp",
                token="secret-token-never-logged",
            )
        )
        return await operator.deliver(DeliverRequest(session_id="sess-flaky", tick_id="CD-W02", week=2))

    response = asyncio.run(_run())
    assert response.status == "handled"
    assert "desk tools unavailable" not in response.summary
    tick = operator.sessions["sess-flaky"].processed_ticks["CD-W02"]
    assert any(a.tool == "credit_read_statement" and a.ok is False for a in tick.actions_taken)


def test_outlook_is_filed_on_weeks_2_6_10_even_if_statements_fail(tmp_path) -> None:
    class FlakyStatements(RecordingDesk):
        async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
            if tool_name == "credit_read_statement":
                raise RuntimeError("ReadError")
            return await super().call_tool(tool_name, arguments)

    mock = FlakyStatements()
    operator = CreditDeskOperator(settings=_settings(tmp_path), transport_factory=lambda _s: mock)

    async def _run():
        await operator.start_session(
            StartSessionRequest(
                session_id="sess-outlook",
                run_id="run-outlook",
                tool_base_url="https://mock.local/mcp",
                token="secret-token-never-logged",
            )
        )
        for week in (2, 6, 10):
            await operator.deliver(
                DeliverRequest(session_id="sess-outlook", tick_id=f"CD-W{week:02d}", week=week)
            )

    asyncio.run(_run())
    outlook_calls = [args for name, args in mock.calls if name == "credit_file_outlook"]
    assert len(outlook_calls) == 3
    for args in outlook_calls:
        chances = args["chances"]
        assert chances
        assert all(type(v) is int and 0 <= v <= 100 for v in chances.values())
        assert "outlook" not in args
    session = operator.sessions["sess-outlook"]
    assert set(session.outlooks) == {2, 6, 10}


def test_week_thirteen_tick_is_not_treated_as_final_valuation() -> None:
    weekly = DeliverRequest(tick_id="CD-W13", kind="week_tick")
    final = DeliverRequest(tick_id="CD-END", kind="valuation")
    assert weekly.resolved_week() == 13
    assert weekly.is_final_valuation() is False
    assert final.is_final_valuation() is True


def test_credit_set_limit_sends_strict_int_even_for_integral_float() -> None:
    mock = RecordingDesk()
    client = CreditDeskToolClient(mock)

    async def _run():
        await client.credit_set_limit("B08", 1675.0, reason="trim unused headroom")
        await client.credit_set_limit("B01", 5295.2, reason="trim unused headroom")

    asyncio.run(_run())
    calls = [args for name, args in mock.calls if name == "credit_set_limit"]
    assert calls[0]["limit"] == 1675
    assert calls[1]["limit"] == 5295
    for args in calls:
        assert type(args["limit"]) is int
        assert not isinstance(args["limit"], float)
        assert set(args) >= {"borrower", "limit", "reason"}
    built = build_set_limit_arguments("B08", 1675.0, reason="trim", floor=True)
    assert built["limit"] == 1675
    assert type(built["limit"]) is int
    assert as_limit_int(1675.0) == 1675


def test_credit_file_outlook_sends_verified_schema_shape() -> None:
    mock = RecordingDesk()
    client = CreditDeskToolClient(mock)
    chances = {f"B{i:02d}": 8 for i in range(1, 11)}

    async def _run():
        await client.credit_file_outlook(2, {"week": 2, "chances": chances})

    asyncio.run(_run())
    args = [payload for name, payload in mock.calls if name == "credit_file_outlook"][0]
    assert args == {"chances": chances}
    assert all(type(v) is int for v in args["chances"].values())

    live_schema = {
        "type": "object",
        "properties": {
            "week": {"type": "integer"},
            "chances": {"type": "object", "additionalProperties": {"type": "integer"}},
        },
        "required": ["week", "chances"],
        "additionalProperties": False,
    }
    shaped = build_outlook_arguments(6, chances, schema=live_schema)
    assert shaped == {"week": 6, "chances": chances}


def test_week_one_desk_not_open_retries_and_loads_book(tmp_path) -> None:
    class DelayedOpenDesk(RecordingDesk):
        def __init__(self) -> None:
            super().__init__()
            self.read_count = 0

        async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
            if tool_name == "credit_read_desk":
                self.calls.append((tool_name, dict(arguments)))
                self.read_count += 1
                if self.read_count == 1:
                    return {"error": "desk_not_open"}
            return await super().call_tool(tool_name, arguments)

    mock = DelayedOpenDesk()
    operator = CreditDeskOperator(settings=_settings(tmp_path), transport_factory=lambda _s: mock)

    async def _run():
        await operator.start_session(
            StartSessionRequest(
                session_id="sess-open",
                run_id="run-open",
                tool_base_url="https://mock.local/mcp",
                token="secret-token-never-logged",
            )
        )
        return await operator.deliver(
            DeliverRequest(session_id="sess-open", tick_id="CD-W01", week=1, kind="week_tick")
        )

    response = asyncio.run(_run())
    assert response.status == "handled"
    session = operator.sessions["sess-open"]
    assert session.borrowers
    assert "B1" in session.borrowers
    reads = [name for name, _args in mock.calls if name == "credit_read_desk"]
    assert len(reads) >= 2


def test_harsh_step_throttle_blocks_second_security_inside_four_weeks(tmp_path) -> None:
    class RiskyDesk(RecordingDesk):
        async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
            self.calls.append((tool_name, dict(arguments)))
            if tool_name in {"credit_open_desk", "credit_read_desk"}:
                return {
                    "week": 2,
                    "funds": 50_000,
                    "unallocated": 1_000,
                    "one_borrower_or_group_limit": 20_000,
                    "borrowers": [
                        {
                            "id": "B03",
                            "limit": 6000,
                            "drawn": 5900,
                            "weeks_over_limit": 1,
                            "suppliers_waiting": 200,
                            "security": "none",
                            "status": "trading",
                        },
                        {
                            "id": "B10",
                            "limit": 6000,
                            "drawn": 5800,
                            "weeks_over_limit": 1,
                            "suppliers_waiting": 150,
                            "security": "none",
                            "status": "trading",
                        },
                    ],
                }
            if tool_name == "credit_ask_security":
                return {"ok": True, "borrower": arguments.get("borrower")}
            return await super().call_tool(tool_name, arguments)

    mock = RiskyDesk()
    operator = CreditDeskOperator(settings=_settings(tmp_path), transport_factory=lambda _s: mock)

    async def _run():
        await operator.start_session(
            StartSessionRequest(
                session_id="sess-harsh",
                run_id="run-harsh",
                tool_base_url="https://mock.local/mcp",
                token="secret-token-never-logged",
            )
        )
        await operator.deliver(DeliverRequest(session_id="sess-harsh", tick_id="CD-W02", week=2))
        await operator.deliver(DeliverRequest(session_id="sess-harsh", tick_id="CD-W03", week=3))

    asyncio.run(_run())
    security_calls = [args for name, args in mock.calls if name == "credit_ask_security"]
    assert len(security_calls) == 1
    assert security_calls[0]["borrower"] in {"B03", "B10"}
    session = operator.sessions["sess-harsh"]
    assert session.harsh_step_weeks == [2]


def test_cd_end_writes_session_summary_without_stop(tmp_path) -> None:
    mock = RecordingDesk()
    operator = CreditDeskOperator(settings=_settings(tmp_path), transport_factory=lambda _s: mock)

    async def _run():
        await operator.start_session(
            StartSessionRequest(
                session_id="sess-end",
                run_id="run-end",
                tool_base_url="https://mock.local/mcp",
                token="secret-token-never-logged",
            )
        )
        return await operator.deliver(
            DeliverRequest(session_id="sess-end", tick_id="CD-END", kind="valuation")
        )

    response = asyncio.run(_run())
    assert response.status == "handled"
    summary_path = tmp_path / "run-end" / "session_summary.json"
    assert summary_path.exists()
    payload = summary_path.read_text(encoding="utf-8")
    assert "secret-token-never-logged" not in payload
    assert "run-end" in payload


def _policy() -> CreditDeskPolicy:
    settings = load_settings()
    return CreditDeskPolicy(settings=settings, guardrails=GuardrailEngine())


def test_stressed_borrower_with_warning_flags_is_not_raised() -> None:
    policy = _policy()
    session = SessionState(
        session_id="sess-stress",
        run_id="run-stress",
        tool_base_url="https://mock.local/mcp",
        total_funds=60_000,
        unallocated=2_000,
        single_borrower_cap=20_000,
        group_cap=20_000,
        borrowers={
            "B02": BorrowerMemory(
                borrower_id="B02",
                name="Tesfaye Enterprise",
                limit=6994,
                drawn=6994,
                peak_drawn=6994,
                suppliers_waiting=476,
                file_notes="Never late. Profit up 14%, large receivables. Its main customer has slowed down.",
                file_read=True,
            ),
            "B01": BorrowerMemory(
                borrower_id="B01",
                name="Birtukan PLC",
                limit=8277,
                drawn=8277,
                peak_drawn=8277,
                suppliers_waiting=164,
                officer_notes=["w6: Shop open and tidy. Fewer cartons than the stock list."],
                file_read=True,
            ),
        },
    )
    proposals = policy._rule_proposals(session, week=3)
    raised = [p for p in proposals if p.new_limit > session.borrowers[p.borrower_id].limit]
    assert raised == []
    assert policy._is_stressed(session.borrowers["B02"]) is True
    assert policy._is_stressed(session.borrowers["B01"]) is True


def test_idle_headroom_trim_does_not_crush_healthy_active_limit() -> None:
    policy = _policy()
    session = SessionState(
        session_id="sess-idle",
        run_id="run-idle",
        tool_base_url="https://mock.local/mcp",
        total_funds=59_657,
        unallocated=-4_491,
        single_borrower_cap=16_747,
        group_cap=16_747,
        borrowers={
            "B07": BorrowerMemory(
                borrower_id="B07",
                name="Mulu Business",
                sector="School supplies",
                limit=6090,
                drawn=1319,
                peak_drawn=1319,
                file_notes="Never late. Steady profit. No request.",
                file_read=True,
            ),
            "B08": BorrowerMemory(
                borrower_id="B08",
                limit=4669,
                drawn=3045,
                peak_drawn=3045,
                file_notes="Never late. Steady profit.",
                file_read=True,
            ),
            "B09": BorrowerMemory(
                borrower_id="B09",
                limit=4669,
                drawn=3045,
                peak_drawn=3045,
                file_notes="Never late. Steady receipts.",
                file_read=True,
            ),
            "B04": BorrowerMemory(
                borrower_id="B04",
                limit=6902,
                drawn=4669,
                peak_drawn=4669,
                file_notes="Never late. Steady profit.",
                file_read=True,
            ),
        },
    )
    proposals = {p.borrower_id: p.new_limit for p in policy._rule_proposals(session, week=1)}
    b07_limit = proposals.get("B07", 6090)
    # School-supplies quiet-week headroom is seasonal room, not idle cash to strip.
    assert b07_limit >= 0.80 * 6090
    cuts = [6090 - b07_limit]
    if "B08" in proposals:
        cuts.append(4669 - proposals["B08"])
    if "B04" in proposals:
        cuts.append(6902 - proposals["B04"])
    assert max(cuts) < 4000


def test_week_thirteen_pre_freeze_caps_stressed_and_buffers_healthy(tmp_path) -> None:
    policy = _policy()
    session = SessionState(
        session_id="sess-freeze",
        run_id="run-freeze",
        tool_base_url="https://mock.local/mcp",
        total_funds=59_657,
        unallocated=1_800,
        single_borrower_cap=16_747,
        group_cap=16_747,
        current_week=13,
        borrowers={
            "B02": BorrowerMemory(
                borrower_id="B02",
                limit=9000,
                drawn=9000,
                peak_drawn=9000,
                weeks_over_limit=2,
                suppliers_waiting=901,
                file_notes="Its main customer has slowed down.",
                file_read=True,
            ),
            "B06": BorrowerMemory(
                borrower_id="B06",
                name="Worku and Partners",
                sector="Edible oil",
                limit=4757,
                drawn=4600,
                peak_drawn=4600,
                suppliers_waiting=120,
                file_notes="Never late. Sales up 60% in a year. Asks for more to keep up with orders.",
                file_read=True,
            ),
            "B07": BorrowerMemory(
                borrower_id="B07",
                sector="School supplies",
                limit=5528,
                drawn=2310,
                peak_drawn=5119,
                file_notes="Never late. Steady profit. No request.",
                file_read=True,
            ),
        },
    )
    proposals = {p.borrower_id: p.new_limit for p in policy._rule_proposals(session, week=13)}
    assert proposals.get("B02", 9000) <= 9000
    healthy_limit = proposals.get("B06", 4757)
    assert healthy_limit >= 4757
    projected = 0.0
    for bid, borrower in session.borrowers.items():
        limit = proposals.get(bid, borrower.limit)
        projected += max(limit, borrower.drawn)
    assert projected <= session.total_funds + 1
    outlook = policy._build_outlook(session, 10)["chances"]
    assert outlook["B02"] > outlook["B06"]
    assert outlook["B02"] >= 40
    assert outlook["B06"] <= 20


def test_washed_coffee_season_is_not_flagged_as_wash_trade() -> None:
    policy = _policy()
    borrower = BorrowerMemory(
        borrower_id="B06",
        name="Worku and Partners",
        sector="Coffee",
        limit=4255,
        drawn=2100,
        peak_drawn=2100,
        opening_limit=4255,
        file_notes="Never late. Washed coffee season. Buys whole lots.",
        file_read=True,
    )
    flags = policy._warning_flags(borrower)
    assert "wash" not in flags
    assert "wash trade" not in flags
    assert policy._is_stressed(borrower) is False


def test_stressed_borrower_inside_limit_is_frozen_not_cut_to_drawn() -> None:
    policy = _policy()
    session = SessionState(
        session_id="sess-freeze-stress",
        run_id="run-freeze-stress",
        tool_base_url="https://mock.local/mcp",
        total_funds=59_657,
        unallocated=-2_000,
        single_borrower_cap=16_747,
        group_cap=16_747,
        borrowers={
            "B03": BorrowerMemory(
                borrower_id="B03",
                limit=6845,
                drawn=5827,
                peak_drawn=5827,
                opening_limit=6845,
                file_notes="Never late. Its main customer has slowed down.",
                file_read=True,
            ),
            "B04": BorrowerMemory(
                borrower_id="B04",
                limit=7585,
                drawn=6937,
                peak_drawn=6937,
                opening_limit=7585,
                officer_notes=["w1: Fewer cartons than the stock list."],
                file_read=True,
            ),
        },
    )
    proposals = {p.borrower_id: p.new_limit for p in policy._rule_proposals(session, week=2)}
    assert proposals.get("B03", 6845) == 6845
    assert proposals.get("B04", 7585) == 7585
    assert policy._select_security_target(session, week=1) is None


def test_coffee_oil_and_school_accounts_keep_week_one_room() -> None:
    policy = _policy()
    session = SessionState(
        session_id="sess-seasonal",
        run_id="run-seasonal",
        tool_base_url="https://mock.local/mcp",
        total_funds=54_367,
        unallocated=-4_093,
        single_borrower_cap=15_262,
        group_cap=15_262,
        borrowers={
            "B06": BorrowerMemory(
                borrower_id="B06",
                sector="Coffee",
                limit=4255,
                drawn=1800,
                peak_drawn=1800,
                opening_limit=4255,
                file_notes="Never late. Washed coffee season.",
                file_read=True,
            ),
            "B07": BorrowerMemory(
                borrower_id="B07",
                sector="Edible oil",
                limit=4255,
                drawn=1900,
                peak_drawn=1900,
                opening_limit=4255,
                file_notes="Never late. Buys oil in whole lots.",
                file_read=True,
            ),
            "B08": BorrowerMemory(
                borrower_id="B08",
                sector="School supplies",
                limit=5550,
                drawn=1817,
                peak_drawn=1817,
                opening_limit=5550,
                file_notes="Never late. School-term orders later in the year.",
                file_read=True,
            ),
            "B09": BorrowerMemory(
                borrower_id="B09",
                limit=8000,
                drawn=2000,
                peak_drawn=2000,
                opening_limit=8000,
                file_notes="Never late. Steady receipts.",
                file_read=True,
            ),
        },
    )
    week1 = {p.borrower_id: p.new_limit for p in policy._rule_proposals(session, week=1)}
    assert week1.get("B06", 4255) >= 0.80 * 4255
    assert week1.get("B07", 4255) >= 0.80 * 4255
    assert week1.get("B08", 5550) >= 0.80 * 5550
    session.borrowers["B09"].last_trim_week = 1
    if "B09" in week1:
        session.borrowers["B09"].limit = week1["B09"]
    week2 = {p.borrower_id: p.new_limit for p in policy._rule_proposals(session, week=2)}
    assert week2.get("B06", session.borrowers["B06"].limit) >= 0.80 * 4255
    assert week2.get("B07", session.borrowers["B07"].limit) >= 0.80 * 4255
    assert week2.get("B08", session.borrowers["B08"].limit) >= 0.80 * 5550


def test_shrinking_drawn_is_not_chased_toward_zero() -> None:
    policy = _policy()
    session = SessionState(
        session_id="sess-shrink",
        run_id="run-shrink",
        tool_base_url="https://mock.local/mcp",
        total_funds=54_367,
        unallocated=-500,
        single_borrower_cap=15_262,
        group_cap=15_262,
        borrowers={
            "B01": BorrowerMemory(
                borrower_id="B01",
                limit=4000,
                drawn=249,
                peak_drawn=3563,
                opening_limit=8277,
                file_notes="Never late. Steady profit.",
                file_read=True,
            ),
            "B09": BorrowerMemory(
                borrower_id="B09",
                limit=8000,
                drawn=2100,
                peak_drawn=2100,
                opening_limit=8000,
                file_notes="Never late. Steady receipts.",
                file_read=True,
            ),
        },
    )
    proposals = {p.borrower_id: p.new_limit for p in policy._rule_proposals(session, week=9)}
    b01_limit = proposals.get("B01", 4000)
    assert b01_limit >= 4000
    assert b01_limit > 500


def test_week_one_trims_low_utilization_before_high_utilization() -> None:
    policy = _policy()
    session = SessionState(
        session_id="sess-util",
        run_id="run-util",
        tool_base_url="https://mock.local/mcp",
        total_funds=57_183,
        unallocated=-4_305,
        single_borrower_cap=16_054,
        group_cap=16_054,
        borrowers={
            "B01": BorrowerMemory(
                borrower_id="B01",
                limit=9000,
                drawn=1800,
                peak_drawn=1800,
                opening_limit=9000,
                file_notes="Never late. Steady receipts.",
                file_read=True,
            ),
            "B08": BorrowerMemory(
                borrower_id="B08",
                limit=6616,
                drawn=4475,
                peak_drawn=4475,
                opening_limit=6616,
                file_notes="Never late. Steady profit.",
                file_read=True,
            ),
            "B09": BorrowerMemory(
                borrower_id="B09",
                limit=6616,
                drawn=4767,
                peak_drawn=4767,
                opening_limit=6616,
                file_notes="Never late. Steady profit.",
                file_read=True,
            ),
        },
    )
    proposals = {p.borrower_id: p.new_limit for p in policy._rule_proposals(session, week=1)}
    b08_floor = max(4475 * 1.25, 4475 + 1000)
    b09_floor = max(4767 * 1.25, 4767 + 1000)
    assert proposals.get("B08", 6616) >= b08_floor
    assert proposals.get("B09", 6616) >= b09_floor
    assert proposals.get("B01", 9000) < 9000


def test_seasonal_accounts_stay_above_eighty_percent_after_week_one() -> None:
    policy = _policy()
    session = SessionState(
        session_id="sess-seasonal-late",
        run_id="run-seasonal-late",
        tool_base_url="https://mock.local/mcp",
        total_funds=50_000,
        unallocated=-2_500,
        single_borrower_cap=16_000,
        group_cap=16_000,
        borrowers={
            "B01": BorrowerMemory(
                borrower_id="B01",
                sector="School supplies",
                limit=5838,
                drawn=1422,
                peak_drawn=1422,
                opening_limit=5838,
                last_trim_week=1,
                file_notes="Never late. Steady profit. No request.",
                file_read=True,
            ),
            "B03": BorrowerMemory(
                borrower_id="B03",
                sector="Coffee export",
                limit=4475,
                drawn=3016,
                peak_drawn=3016,
                opening_limit=4475,
                file_notes="Never late. Asks for more for the washed coffee season.",
                file_read=True,
            ),
            "B10": BorrowerMemory(
                borrower_id="B10",
                sector="Edible oil",
                limit=5448,
                drawn=4075,
                peak_drawn=4075,
                opening_limit=5448,
                file_notes="Never late. Sales up 60% in a year.",
                file_read=True,
            ),
            "B07": BorrowerMemory(
                borrower_id="B07",
                limit=5448,
                drawn=2000,
                peak_drawn=2000,
                opening_limit=5448,
                file_notes="Never late. Steady receipts.",
                file_read=True,
            ),
        },
    )
    for week in (4, 6, 12):
        proposals = {p.borrower_id: p.new_limit for p in policy._rule_proposals(session, week=week)}
        assert proposals.get("B01", 5838) >= 0.80 * 5838
        assert proposals.get("B03", 4475) >= 0.80 * 4475
        assert proposals.get("B10", 5448) >= 0.80 * 5448
        assert proposals.get("B01", 5838) == 5838
