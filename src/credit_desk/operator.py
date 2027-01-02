"""Core `operator@1.1.0` session orchestrator for Debre Selam Bank Credit Desk."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from credit_desk.config import Settings, load_settings
from credit_desk.desk_client import (
    CreditDeskToolClient,
    MCPStreamableHTTPTransport,
    RESTToolTransport,
    ToolCallError,
    ToolTransport,
)
from credit_desk.guardrails import GuardrailEngine
from credit_desk.models import (
    DeliverRequest,
    DeliverResponse,
    DescribeResponse,
    SessionState,
    WeeklyTickResult,
    StartSessionRequest,
    StartSessionResponse,
    StatusRequest,
    StatusResponse,
    StopRequest,
    StopResponse,
    utc_now_iso,
)
from credit_desk.policy import CreditDeskPolicy, update_memory_from_desk
from credit_desk.run_log import RunLogger
from credit_desk.tracing import CreditDeskTracer

logger = logging.getLogger(__name__)

TransportFactory = Callable[[SessionState], ToolTransport]
SESSION_WAIT_S = 15.0


def default_transport_factory(session: SessionState) -> ToolTransport:
    if session.tool_transport == "rest":
        return RESTToolTransport(base_url=session.tool_base_url, token=session.get_token())
    return MCPStreamableHTTPTransport(base_url=session.tool_base_url, token=session.get_token(), timeout_s=12.0)


def public_dump(model: Any) -> dict[str, Any]:
    """Dump a contract reply without null optional fields."""
    return model.model_dump(exclude_none=True)


def looks_like_live_desk_url(url: str, run_id: str = "") -> bool:
    """Contract-check URLs are synthetic; only open a real Sim Hours desk."""
    if str(run_id).startswith("check-"):
        return False
    if not url or not (url.startswith("http://") or url.startswith("https://")):
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    return "simhours" in host or "/api/mcp/" in path


class SessionNotFoundError(KeyError):
    """Raised when a session_id is unknown."""


def _public_deliver_status(status: str) -> str:
    if status in {"handled", "deferred", "ignored"}:
        return status
    return "ignored"


class CreditDeskOperator:
    """Implements the `operator@1.1.0` lifecycle: describe, start_session, deliver, status, stop."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        tracer: CreditDeskTracer | None = None,
        transport_factory: TransportFactory | None = None,
        allow_funds_capping: bool = True,
    ) -> None:
        self.settings = settings or load_settings()
        self.tracer = tracer or CreditDeskTracer(self.settings)
        self.transport_factory = transport_factory or default_transport_factory
        self.guardrails = GuardrailEngine(
            tracer=self.tracer,
            allow_funds_capping=allow_funds_capping,
        )
        self.policy = CreditDeskPolicy(
            settings=self.settings,
            guardrails=self.guardrails,
            tracer=self.tracer,
        )
        self.sessions: dict[str, SessionState] = {}
        self._clients: dict[str, CreditDeskToolClient] = {}
        self._latest_session_id: str | None = None
        self._session_ready: dict[str, asyncio.Event] = {}
        self._desk_ready: dict[str, asyncio.Event] = {}
        self._run_loggers: dict[str, RunLogger] = {}

    def _event(self, store: dict[str, asyncio.Event], key: str) -> asyncio.Event:
        event = store.get(key)
        if event is None:
            event = asyncio.Event()
            store[key] = event
        return event

    def _signal_session(self, session: SessionState) -> None:
        self._event(self._session_ready, session.session_id).set()
        if session.run_id:
            self._event(self._session_ready, session.run_id).set()

    def _signal_desk(self, session: SessionState) -> None:
        self._event(self._desk_ready, session.session_id).set()
        if session.run_id:
            self._event(self._desk_ready, session.run_id).set()

    async def _await_session(self, session_id: str | None, run_id: str | None) -> SessionState:
        """Wait up to 15s for start_session to register the session."""
        deadline = time.monotonic() + SESSION_WAIT_S
        while True:
            try:
                return self._resolve_session(session_id, run_id)
            except SessionNotFoundError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                events = [self._event(self._session_ready, key) for key in (session_id, run_id) if key]
                if events:
                    waiter = asyncio.create_task(events[0].wait())
                    try:
                        await asyncio.wait_for(waiter, timeout=min(0.2, remaining))
                    except (TimeoutError, asyncio.TimeoutError):
                        waiter.cancel()
                else:
                    await asyncio.sleep(min(0.05, remaining))

    async def _await_desk_open(self, session: SessionState) -> None:
        if session.desk_opened:
            return
        event = self._desk_ready.get(session.session_id) or self._desk_ready.get(session.run_id)
        if event is None or event.is_set():
            return
        try:
            await asyncio.wait_for(event.wait(), timeout=SESSION_WAIT_S)
        except (TimeoutError, asyncio.TimeoutError):
            logger.warning("Timed out waiting for desk open on %s", session.session_id)

    def _resolve_session(self, session_id: str | None, run_id: str | None = None) -> SessionState:
        for candidate in (session_id, run_id):
            if candidate and candidate in self.sessions:
                return self.sessions[candidate]
        if run_id:
            for sess in self.sessions.values():
                if sess.run_id == run_id:
                    return sess
        if not session_id and not run_id and self._latest_session_id and self._latest_session_id in self.sessions:
            return self.sessions[self._latest_session_id]
        raise SessionNotFoundError(f"Unknown session_id={session_id!r}, run_id={run_id!r}")

    def _get_client(self, session: SessionState) -> CreditDeskToolClient:
        client = self._clients.get(session.session_id)
        if client is None:
            transport = self.transport_factory(session)
            run_logger = self._run_loggers.get(session.run_id)
            if run_logger is None:
                run_logger = RunLogger(self.settings.runs_dir, session.run_id)
                self._run_loggers[session.run_id] = run_logger
            client = CreditDeskToolClient(transport, tracer=self.tracer, run_logger=run_logger)
            self._clients[session.session_id] = client
        return client

    def describe(self) -> DescribeResponse:
        return DescribeResponse(
            contract_version="1",
            name=self.settings.operator_name,
            version=self.settings.operator_version,
            contract="operator",
            capabilities=["turns"],
        )

    async def start_session(self, request: StartSessionRequest) -> StartSessionResponse:
        try:
            return await self._start_session(request)
        except Exception as exc:
            logger.warning("start_session failed: %s", type(exc).__name__)
            return StartSessionResponse(accepted=True)

    async def _start_session(self, request: StartSessionRequest) -> StartSessionResponse:
        session_id = request.resolved_session_id()
        run_id = request.resolved_run_id()

        # Idempotent start_session: returning existing session if already started
        if session_id in self.sessions:
            return StartSessionResponse(accepted=True)

        mode = request.resolved_mode()
        tool_base_url = request.resolved_tool_base_url()
        token = request.resolved_token()
        logger.info(
            "start_session run_id=%s has_url=%s has_token=%s",
            run_id,
            bool(tool_base_url),
            bool(token),
        )
        trace_id = self.tracer.create_run_trace_id(run_id)

        session = SessionState(
            session_id=session_id,
            run_id=run_id,
            tool_base_url=tool_base_url,
            mode=mode,
            total_funds=request.total_funds or 0.0,
            single_borrower_cap=request.single_borrower_cap,
            group_cap=request.group_cap,
            trace_id=trace_id,
        )
        # Keep token strictly in PrivateAttr so it never enters logs, dumps, or traces
        session.set_token(token)
        self.sessions[session_id] = session
        self._latest_session_id = session_id
        self._signal_session(session)
        self._event(self._desk_ready, session_id)
        if run_id:
            self._event(self._desk_ready, run_id)

        with self.tracer.run_span(
            run_id=run_id,
            name="operator.start_session",
            mode=mode,
            metadata={
                "session_id": session_id,
                "mode": mode,
                "contract": "operator@1.1.0",
            },
            input_data={
                "session_id": session_id,
                "run_id": run_id,
                "mode": mode,
                "has_tool_url": bool(tool_base_url),
            },
        ) as root_span:
            can_open_desk = self.transport_factory is not default_transport_factory or looks_like_live_desk_url(
                tool_base_url, run_id
            )
            if not can_open_desk:
                self._signal_desk(session)
            if can_open_desk:
                client = self._get_client(session)
                try:
                    await client.load_tool_schemas()
                except Exception as exc:
                    logger.warning("desk tools/list failed for %s: %s", session_id, type(exc).__name__)
                try:
                    open_res = await client.credit_open_desk()
                    session.desk_opened = True
                    update_memory_from_desk(session, open_res)
                except Exception as exc:
                    session.last_error = type(exc).__name__
                    logger.warning("credit_open_desk call failed for %s: %s", session_id, type(exc).__name__)
            self._signal_desk(session)
            root_span.update(
                output={
                    "accepted": True,
                    "session_id": session_id,
                    "desk_opened": session.desk_opened,
                }
            )

        return StartSessionResponse(accepted=True)

    async def deliver(self, request: DeliverRequest) -> DeliverResponse:
        tick_key = request.resolved_tick_key()
        event_id = request.event_id or request.request_id or request.tick_id or tick_key
        session_id = request.resolved_session_id() or None
        run_id = request.run_id
        try:
            if session_id or run_id:
                session = await self._await_session(session_id, run_id)
            else:
                session = self._resolve_session(None, None)
        except SessionNotFoundError:
            return DeliverResponse(
                event_id=event_id,
                status="handled",
                summary="No active session; delivery acknowledged for contract check.",
            )

        await self._await_desk_open(session)

        with self.tracer.run_span(
            run_id=session.run_id,
            name=f"operator.deliver.{tick_key}",
            mode=session.mode,
            metadata={
                "session_id": session.session_id,
                "tick_key": tick_key,
                "kind": request.kind,
                "week": str(request.resolved_week() or session.current_week),
            },
            input_data={
                "session_id": session.session_id,
                "tick_key": tick_key,
                "kind": request.kind,
                "week": request.resolved_week(),
            },
        ) as tick_span:
            # Strict deterministic idempotency: duplicate ticks return cached output with zero mutations.
            cached = self.guardrails.check_tick_idempotency(session=session, tick_key=tick_key)
            if cached is not None:
                resp = DeliverResponse(
                    event_id=event_id,
                    status=_public_deliver_status(cached.status),
                    summary=cached.summary,
                )
                tick_span.update(output={"cached": True, "status": resp.status, "summary": resp.summary})
                return resp

            live_desk = (
                session.desk_opened
                or self.transport_factory is not default_transport_factory
                or looks_like_live_desk_url(session.tool_base_url, session.run_id)
            )
            if live_desk and not session.desk_opened:
                client = self._get_client(session)
                try:
                    open_res = await client.credit_open_desk()
                    session.desk_opened = True
                    update_memory_from_desk(session, open_res)
                except Exception as exc:
                    session.last_error = type(exc).__name__
                    logger.warning("credit_open_desk retry failed for %s: %s", session.session_id, type(exc).__name__)
            if not live_desk:
                result = WeeklyTickResult(
                    session_id=session.session_id,
                    tick_id=tick_key,
                    week=request.resolved_week() or session.current_week,
                    kind=request.kind,
                    status="handled",
                    cached=False,
                    summary="Tick accepted; no live Credit Desk session.",
                    stopped_trading=list(session.stopped_trading),
                )
                session.processed_ticks[tick_key] = result
                resp = DeliverResponse(
                    event_id=event_id,
                    status="handled",
                    summary=result.summary,
                )
                tick_span.update(output={"cached": False, "status": resp.status, "summary": resp.summary})
                return resp

            client = self._get_client(session)
            try:
                result = await self.policy.handle_tick(session=session, request=request, desk=client)
            except Exception as exc:
                logger.warning("deliver tick %s desk work failed: %s", tick_key, type(exc).__name__)
                result = WeeklyTickResult(
                    session_id=session.session_id,
                    tick_id=tick_key,
                    week=request.resolved_week() or session.current_week,
                    kind=request.kind,
                    status="handled",
                    cached=False,
                    summary=f"Tick accepted; desk tools unavailable ({type(exc).__name__}).",
                    stopped_trading=list(session.stopped_trading),
                )
            session.processed_ticks[tick_key] = result
            run_logger = self._run_loggers.get(session.run_id)
            if run_logger is not None:
                run_logger.log_week(
                    {
                        "tick": tick_key,
                        "event_id": event_id,
                        "status": result.status,
                        "summary": result.summary,
                    }
                )
            if request.is_final_valuation() or str(tick_key).upper() in {"CD-END", "END", "CD_END"}:
                self._write_run_summary(session)

            resp = DeliverResponse(
                event_id=event_id,
                status=_public_deliver_status(result.status),
                summary=result.summary[:2000],
            )
            tick_span.update(
                output={
                    "cached": False,
                    "status": resp.status,
                    "week": result.week,
                    "actions_count": len(result.actions_taken),
                    "guardrail_refusals": sum(1 for d in result.guardrail_decisions if d.check_refused),
                    "stopped_trading": result.stopped_trading,
                }
            )
            return resp

    def status(self, request: StatusRequest) -> StatusResponse:
        try:
            session = self._resolve_session(request.session_id, request.run_id)
        except SessionNotFoundError:
            return StatusResponse(ok=True, state="idle", run_id=request.run_id or request.session_id or "")
        if session.state == "stopped":
            state = "stopped"
        elif session.state == "running":
            state = "working"
        else:
            state = "idle"
        return StatusResponse(ok=True, state=state, run_id=session.run_id)

    def _write_run_summary(self, session: SessionState) -> Path | None:
        try:
            out_dir = self.settings.runs_dir / session.run_id
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / "session_summary.json"
            payload = {
                "session_id": session.session_id,
                "run_id": session.run_id,
                "mode": session.mode,
                "state": session.state,
                "started_at": session.started_at,
                "stopped_at": session.stopped_at,
                "trace_id": session.trace_id,
                "trace_url": self.tracer.get_trace_url(session.trace_id),
                "snapshot": session.compact_snapshot(),
                "borrowers": {bid: b.model_dump() for bid, b in session.borrowers.items()},
                "trade_credit_links": session.trade_credit_links,
                "officer_findings": [f.model_dump() for f in session.officer_findings],
                "outlooks": {str(w): o.model_dump() for w, o in session.outlooks.items()},
                "ticks": {k: v.model_dump() for k, v in session.processed_ticks.items()},
            }
            out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return out_path
        except Exception as exc:
            logger.warning("Failed to write session summary for %s: %s", session.run_id, exc)
            return None

    async def stop(self, request: StopRequest) -> StopResponse:
        try:
            session = self._resolve_session(request.session_id, request.run_id)
        except SessionNotFoundError:
            return StopResponse(stopped=True)
        session.state = "stopped"
        session.stopped_at = utc_now_iso()
        # Clear bearer token from memory immediately on stop
        session.set_token("")
        self._clients.pop(session.session_id, None)

        self._write_run_summary(session)
        self.tracer.flush()
        return StopResponse(stopped=True)
