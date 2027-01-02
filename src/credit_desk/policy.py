"""Compact weekly memory maintenance and conservative Step-1 Credit Desk policy.

All limit changes proposed by the policy (or optional LLM advisor) pass strictly
through `GuardrailEngine.evaluate_limit_change` before `credit_set_limit` is called.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from typing import Any

import httpx

from credit_desk.config import Settings
from credit_desk.desk_client import (
    DESK_READ_RETRY_ATTEMPTS,
    DESK_READ_RETRY_DELAY_S,
    CreditDeskToolClient,
    as_limit_int,
    interpret_tool_result,
    is_desk_not_open,
    unwrap_desk_payload,
)
from credit_desk.guardrails import GuardrailEngine
from credit_desk.run_log import RunLogger
from credit_desk.models import (
    ActionRecord,
    BorrowerMemory,
    DeliverRequest,
    GuardrailDecision,
    LimitProposal,
    OfficerFinding,
    OutlookRecord,
    SessionState,
    WeeklyTickResult,
)
from credit_desk.tracing import CreditDeskTracer

logger = logging.getLogger(__name__)

OUTLOOK_DEADLINE_WEEKS = (2, 6, 10)
MAX_OFFICER_VISITS_PER_WEEK = 2
TICK_BUDGET_S = 18.0
OUTLOOK_RESERVE_S = 4.0
HARSH_STEP_WINDOW_WEEKS = 4
STOP_TRADING_OVER_LIMIT_WEEKS = 5
PRE_FREEZE_WEEKS = (11, 12, 13)
WARNING_PHRASES = (
    "main customer has slowed",
    "main customer slowed",
    "lost its main customer",
    "lost its main",
    "customer has slowed",
    "fewer cartons than the stock list",
    "fewer cartons",
    "missing inventory",
    "stock list",
    "loss of",
    "equity thin",
    "thin equity",
    "cash withdrawn",
    "cash diversion",
    "large withdrawal",
    "matching sums",
    "wash trade",
    "wash-trade",
    "round-trip",
    "round trip",
    "matching in and out",
    "matching in/out",
    "same company in and out",
    "bureau",
    "projects had moved",
    "waiting on a bureau",
)


def _extract_float(data: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        val = data.get(key)
        if val is not None:
            try:
                return float(val)
            except (TypeError, ValueError):
                pass
    return default


def _compact_text(raw: Any, max_chars: int = 240) -> str:
    if isinstance(raw, str):
        text = " ".join(raw.split())
    elif isinstance(raw, dict):
        text = " ".join(str(raw.get("text") or raw.get("summary") or raw.get("content") or raw).split())
    else:
        text = " ".join(str(raw).split())
    return text[:max_chars]


def update_memory_from_desk(session: SessionState, desk_data: Any) -> list[str]:
    """Ingest `credit_read_desk` payload into compact `SessionState` memory.

    Returns the list of borrower IDs that have stopped trading.
    """
    desk_data = unwrap_desk_payload(desk_data)
    if not isinstance(desk_data, dict):
        return list(session.stopped_trading)

    if desk_data.get("week") is not None:
        try:
            session.current_week = int(desk_data["week"])
        except (TypeError, ValueError):
            pass

    for funds_key in ("total_funds", "funds", "pool_funds", "available_pool", "fund_pool"):
        if desk_data.get(funds_key) is not None:
            try:
                session.total_funds = float(desk_data[funds_key])
                break
            except (TypeError, ValueError):
                pass

    if desk_data.get("unallocated") is not None:
        try:
            session.unallocated = float(desk_data["unallocated"])
        except (TypeError, ValueError):
            pass

    if desk_data.get("bank_capital") is not None:
        try:
            session.bank_capital = float(desk_data["bank_capital"])
        except (TypeError, ValueError):
            pass

    cap = desk_data.get("one_borrower_or_group_limit")
    if cap is None:
        cap = desk_data.get("single_borrower_cap")
    if cap is not None:
        try:
            session.single_borrower_cap = float(cap)
        except (TypeError, ValueError):
            pass

    group_cap = desk_data.get("group_cap", cap)
    if group_cap is not None:
        try:
            session.group_cap = float(group_cap)
        except (TypeError, ValueError):
            pass

    raw_borrowers = desk_data.get("borrowers") or desk_data.get("accounts") or []
    if isinstance(raw_borrowers, dict):
        items = [{"borrower_id": k, **(v if isinstance(v, dict) else {})} for k, v in raw_borrowers.items()]
    elif isinstance(raw_borrowers, list):
        items = [b for b in raw_borrowers if isinstance(b, dict)]
    else:
        items = []

    stopped: list[str] = []
    for row in items:
        bid = str(row.get("borrower") or row.get("borrower_id") or row.get("id") or row.get("code") or "").strip()
        if not bid:
            continue
        existing = session.borrowers.get(bid) or BorrowerMemory(borrower_id=bid)
        existing.name = str(row.get("name") or existing.name or bid)
        existing.sector = str(row.get("sector") or existing.sector or "")
        group_val = row.get("group_id") if row.get("group_id") is not None else row.get("group")
        if group_val is not None:
            existing.group_id = str(group_val).strip() or None
        if isinstance(row.get("owners"), list):
            existing.owners = [str(o) for o in row["owners"] if o]
        existing.limit = _extract_float(row, "limit", "credit_limit", default=existing.limit)
        existing.drawn = _extract_float(row, "drawn", "balance", "utilized", default=existing.drawn)
        existing.peak_drawn = max(existing.peak_drawn, existing.drawn, 0.0)
        if existing.opening_limit <= 0 and existing.limit > 0:
            existing.opening_limit = existing.limit
        existing.weeks_over_limit = int(_extract_float(row, "weeks_over_limit", default=existing.weeks_over_limit))
        existing.suppliers_waiting = _extract_float(row, "suppliers_waiting", default=existing.suppliers_waiting)
        status_str = str(row.get("status") or existing.status or "active").lower()
        existing.status = status_str
        is_stopped = bool(
            row.get("stopped_trading")
            or row.get("defaulted")
            or status_str in {"stopped", "stopped_trading", "stopped trading", "closed", "defaulted", "insolvent"}
        )
        existing.stopped_trading = is_stopped
        if is_stopped:
            stopped.append(bid)
        security_val = row.get("security_status") if row.get("security_status") is not None else row.get("security")
        if security_val is not None:
            existing.security_status = str(security_val)
            if str(security_val).lower() not in {"", "none", "null"}:
                existing.security_requested = True
        flags = row.get("risk_flags") or row.get("flags")
        if isinstance(flags, list):
            existing.risk_flags = sorted({str(f) for f in flags if f})
        if existing.weeks_over_limit > 0 and "weeks_over_limit" not in existing.risk_flags:
            existing.risk_flags.append("weeks_over_limit")
        if existing.suppliers_waiting > 0 and "suppliers_waiting" not in existing.risk_flags:
            existing.risk_flags.append("suppliers_waiting")
        session.borrowers[bid] = existing

    # Also capture top-level stopped_trading list if provided directly by desk
    top_stopped = desk_data.get("stopped_trading")
    if isinstance(top_stopped, list):
        for bid in top_stopped:
            bid_s = str(bid)
            if bid_s not in stopped:
                stopped.append(bid_s)
            if bid_s in session.borrowers:
                session.borrowers[bid_s].stopped_trading = True

    session.stopped_trading = sorted(set(stopped))
    return session.stopped_trading


def update_memory_from_file(session: SessionState, borrower_id: str, file_data: Any) -> None:
    """Distill `credit_read_file` into compact borrower metadata & trade-credit links."""
    file_data = unwrap_desk_payload(file_data)
    if not isinstance(file_data, dict):
        return
    borrower = session.borrowers.get(borrower_id) or BorrowerMemory(borrower_id=borrower_id)
    group_val = file_data.get("group_id") or file_data.get("group")
    if group_val:
        borrower.group_id = str(group_val)
    owners = file_data.get("owners") or file_data.get("beneficial_owners")
    if isinstance(owners, str) and owners.strip():
        borrower.owners = [owners.strip()]
    elif isinstance(owners, list):
        borrower.owners = [str(o) for o in owners if o]
    borrower.file_read = True
    notes = file_data.get("notes") or file_data.get("file_notes") or file_data.get("text") or ""
    if notes:
        borrower.file_notes = _compact_text(notes, max_chars=800)
    suppliers = file_data.get("suppliers") or []
    buyers = file_data.get("buyers") or file_data.get("customers") or []
    if isinstance(suppliers, list):
        borrower.suppliers = [str(s) for s in suppliers if s]
        for sup in borrower.suppliers:
            link = {"supplier": sup, "buyer": borrower_id}
            if link not in session.trade_credit_links:
                session.trade_credit_links.append(link)
    if isinstance(buyers, list):
        borrower.buyers = [str(b) for b in buyers if b]
        for buy in borrower.buyers:
            link = {"supplier": borrower_id, "buyer": buy}
            if link not in session.trade_credit_links:
                session.trade_credit_links.append(link)
    session.borrowers[borrower_id] = borrower


def update_memory_from_statement(session: SessionState, borrower_id: str, week: int, stmt_data: Any) -> None:
    """Store only a compact statement summary (never raw multi-week statement dumps)."""
    borrower = session.borrowers.get(borrower_id)
    if borrower is None:
        return
    stmt_data = unwrap_desk_payload(stmt_data)
    borrower.last_statement_week = week
    borrower.last_statement_summary = _compact_text(stmt_data, max_chars=200)
    if isinstance(stmt_data, dict):
        for flag_key in ("late_payments", "overdue", "bounced_cheques", "dishonoured"):
            val = stmt_data.get(flag_key)
            if val and f"{flag_key}" not in borrower.risk_flags:
                borrower.risk_flags.append(flag_key)


class CreditDeskPolicy:
    """Weekly desk orchestration policy with optional LLM advisor and strict guardrails."""

    def __init__(
        self,
        *,
        settings: Settings,
        guardrails: GuardrailEngine,
        tracer: CreditDeskTracer | None = None,
    ) -> None:
        self.settings = settings
        self.guardrails = guardrails
        self.tracer = tracer

    def _run_logger(self, session: SessionState, desk: CreditDeskToolClient) -> RunLogger:
        if desk.run_logger is not None:
            return desk.run_logger
        logger_obj = RunLogger(self.settings.runs_dir, session.run_id)
        desk.run_logger = logger_obj
        return logger_obj

    def _record_action(
        self,
        actions: list[ActionRecord],
        *,
        tool: str,
        args: dict[str, Any],
        result: Any = None,
        error: str | None = None,
        summary: str = "",
    ) -> bool:
        if error:
            actions.append(ActionRecord(tool=tool, args=args, ok=False, summary=error[:300]))
            return False
        ok, detail = interpret_tool_result(result)
        actions.append(
            ActionRecord(
                tool=tool,
                args=args,
                ok=ok,
                summary=(summary or detail)[:300],
            )
        )
        return ok

    async def _optional_llm_proposals(
        self,
        session: SessionState,
        week: int,
    ) -> list[LimitProposal]:
        """Optional OpenAI-compatible LLM advisor traced as a Langfuse `generation`."""
        if not self.settings.llm_configured or not self.settings.llm_api_base_url:
            return []

        prompt_payload = {
            "week": week,
            "total_funds": session.total_funds,
            "single_borrower_cap": session.single_borrower_cap,
            "group_cap": session.group_cap,
            "market_summary": session.market_summary,
            "borrowers": [b.model_dump() for b in session.borrowers.values()],
        }
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a conservative credit desk advisor for Debre Selam Bank. "
                    "Return JSON {\"proposals\": [{\"borrower_id\": str, \"new_limit\": float, "
                    "\"reason\": str, \"distress_authorized\": bool}]}. Propose changes only when warranted."
                ),
            },
            {"role": "user", "content": json.dumps(prompt_payload)},
        ]

        url = self.settings.llm_api_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }

        if self.tracer is not None:
            cm = self.tracer.observation(
                as_type="generation",
                name="credit_desk.llm_advisor",
                model=self.settings.llm_model,
                input_data={"week": week, "borrower_count": len(session.borrowers)},
            )
        else:
            from contextlib import nullcontext

            cm = nullcontext(None)

        with cm as gen:
            try:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    resp = await client.post(
                        url,
                        headers=headers,
                        json={
                            "model": self.settings.llm_model,
                            "messages": messages,
                            "temperature": 0.0,
                            "response_format": {"type": "json_object"},
                        },
                    )
                    resp.raise_for_status()
                    body = resp.json()
                content = body["choices"][0]["message"]["content"]
                usage = body.get("usage") or {}
                if gen is not None:
                    gen.update(
                        output=content[:1000],
                        usage_details={
                            "input": int(usage.get("prompt_tokens", 0)),
                            "output": int(usage.get("completion_tokens", 0)),
                            "total": int(usage.get("total_tokens", 0)),
                        },
                        cost_details={"total": 0.0},
                    )
                parsed = json.loads(content)
                return [LimitProposal.model_validate(p) for p in parsed.get("proposals", [])]
            except Exception as exc:
                logger.warning("Optional LLM advisor skipped (%s); falling back to rules.", type(exc).__name__)
                if gen is not None:
                    gen.update(output={"error": type(exc).__name__})
                return []

    def _select_officer_targets(self, session: SessionState, week: int) -> list[str]:
        """Choose up to 2 borrowers/week to send a credit officer to (prioritizing risk & staleness)."""
        already_sent = session.officer_visits_by_week.get(week, 0)
        remaining = max(0, MAX_OFFICER_VISITS_PER_WEEK - already_sent)
        if remaining == 0:
            return []

        visited_ids = {f.borrower_id for f in session.officer_findings}
        candidates = [b for b in session.borrowers.values() if not b.stopped_trading]
        # Rank by: has risk flags -> high utilization (>85%) -> not yet visited -> highest exposure
        candidates.sort(
            key=lambda b: (
                len(b.risk_flags) > 0,
                (b.drawn / b.limit) if b.limit > 0 else 0.0,
                b.borrower_id not in visited_ids,
                b.exposure,
            ),
            reverse=True,
        )
        return [b.borrower_id for b in candidates[:remaining]]

    def _evidence_text(self, borrower: BorrowerMemory) -> str:
        parts = [borrower.file_notes, borrower.last_statement_summary, *borrower.officer_notes]
        return " ".join(part for part in parts if part).lower()

    def _warning_flags(self, borrower: BorrowerMemory) -> list[str]:
        text = self._evidence_text(borrower)
        flags: list[str] = []
        washed_coffee = "washed coffee" in text
        for phrase in WARNING_PHRASES:
            if washed_coffee and phrase in {
                "wash trade",
                "wash-trade",
                "round-trip",
                "round trip",
                "matching in and out",
                "matching in/out",
                "same company in and out",
            }:
                continue
            if phrase in text and phrase not in flags:
                flags.append(phrase)
        peak = max(borrower.peak_drawn, 0.0)
        if peak >= 500 and borrower.drawn >= 0 and borrower.drawn < 0.55 * peak:
            flags.append("sharp_drop_in_drawn")
        if borrower.weeks_over_limit >= 1:
            flags.append("weeks_over_limit")
        return flags

    def _is_stressed(self, borrower: BorrowerMemory) -> bool:
        if borrower.stopped_trading:
            return True
        warnings = self._warning_flags(borrower)
        if warnings:
            return True
        # Supplier-waiting plus a real deterioration note is stress; "never late" is not.
        if borrower.suppliers_waiting > 0:
            text = self._evidence_text(borrower).replace("never late", "")
            if any(token in text for token in ("slowed", "lost", " loss", "fewer cartons", "late ", "was late")):
                return True
        return False

    def _is_healthy_growing(self, borrower: BorrowerMemory) -> bool:
        if borrower.stopped_trading or self._is_stressed(borrower):
            return False
        util = (borrower.drawn / borrower.limit) if borrower.limit > 0 else 0.0
        whole_lot = self._is_protected_seasonal(borrower) and (
            "coffee" in self._account_text(borrower) or "oil" in self._account_text(borrower)
        )
        text = self._evidence_text(borrower)
        steady = any(token in text for token in ("never late", "steady", "sales up", "profit up", "orders"))
        return util >= 0.80 or whole_lot or steady or borrower.suppliers_waiting > 0

    def _account_text(self, borrower: BorrowerMemory) -> str:
        return f"{borrower.sector} {borrower.file_notes} {borrower.name}".lower()

    def _is_protected_seasonal(self, borrower: BorrowerMemory) -> bool:
        text = self._account_text(borrower)
        return "coffee" in text or "oil" in text or "school" in text

    def _protected_floor(self, borrower: BorrowerMemory) -> float:
        opening = borrower.opening_limit or borrower.limit
        return max(0.80 * opening, max(borrower.drawn, 0.0))

    def _safe_limit_floor(self, borrower: BorrowerMemory) -> float:
        drawn = max(borrower.drawn, 0.0)
        return max(drawn * 1.25, drawn + 1000.0, drawn)

    def _utilization(self, borrower: BorrowerMemory) -> float:
        if borrower.limit <= 0:
            return 0.0
        return max(borrower.drawn, 0.0) / borrower.limit

    def _safety_buffer(self, borrower: BorrowerMemory) -> float:
        peak = max(borrower.peak_drawn, borrower.drawn, 0.0)
        base = max(400.0, 0.18 * max(borrower.limit, peak, 1.0))
        if self._is_protected_seasonal(borrower):
            base = max(base, 0.22 * max(borrower.limit, peak, borrower.opening_limit, 1.0))
        return base

    def _outlook_chance(self, session: SessionState, borrower: BorrowerMemory) -> int:
        util = (borrower.drawn / borrower.limit) if borrower.limit > 0 else 0.0
        if borrower.stopped_trading:
            return 95
        stressed = self._is_stressed(borrower)
        warnings = self._warning_flags(borrower)
        if stressed or borrower.weeks_over_limit >= 1:
            chance = 42
            if borrower.weeks_over_limit >= 3:
                chance = max(chance, 78)
            elif borrower.weeks_over_limit >= 1:
                chance = max(chance, 58)
            if borrower.suppliers_waiting > 0:
                chance = max(chance, 48)
            if warnings:
                chance = max(chance, 50)
            if borrower.group_id:
                peers = [
                    other
                    for other in session.borrowers.values()
                    if other.borrower_id != borrower.borrower_id and other.group_id == borrower.group_id
                ]
                if any(peer.stopped_trading or peer.weeks_over_limit >= 2 for peer in peers):
                    chance = max(chance, 62)
            return min(chance, 95)
        chance = 7
        if util >= 0.95:
            chance = 14
        elif util >= 0.85:
            chance = 11
        sector = borrower.sector.lower()
        market = (session.market_summary or "").lower()
        if "oil" in sector and ("101" in market or "fell" in market or "price" in market):
            chance = max(chance, 16)
        return min(chance, 20)

    def _build_outlook(self, session: SessionState, week: int) -> dict[str, Any]:
        """File the chance, in percent, that each borrower stops trading before valuation."""
        chances = {
            bid: self._outlook_chance(session, borrower)
            for bid, borrower in sorted(session.borrowers.items())
        }
        return {"week": week, "chances": chances}

    def _outlook_due_week(self, request: DeliverRequest, week: int) -> int | None:
        """Return the outlook deadline week for this tick, preferring the tick id."""
        tick_week = request.resolved_week()
        if tick_week in OUTLOOK_DEADLINE_WEEKS:
            return tick_week
        if week in OUTLOOK_DEADLINE_WEEKS:
            return week
        return None

    async def _file_outlook_if_due(
        self,
        *,
        session: SessionState,
        request: DeliverRequest,
        desk: CreditDeskToolClient,
        week: int,
        actions: list[ActionRecord],
    ) -> None:
        """File week 2/6/10 outlooks even if later optional reads fail."""
        due_week = self._outlook_due_week(request, week)
        if due_week is None or due_week in session.outlooks or not session.borrowers:
            return
        outlook_payload = self._build_outlook(session, due_week)
        chances = outlook_payload.get("chances") or {}
        if not chances or any(not isinstance(v, int) or v < 0 or v > 100 for v in chances.values()):
            logger.warning("Outlook percents invalid for week %s; filing skipped", due_week)
            return
        try:
            outlook_res = await desk.credit_file_outlook(
                due_week,
                outlook_payload,
                idempotency_key=None,
            )
            if self._record_action(actions, tool="credit_file_outlook", args={"week": due_week}, result=outlook_res):
                session.outlooks[due_week] = OutlookRecord(week=due_week, outlook=outlook_payload)
        except Exception as exc:
            self._record_action(actions, tool="credit_file_outlook", args={"week": due_week}, error=str(exc))

    def _remaining_unallocated(self, session: SessionState, targets: dict[str, float]) -> float:
        funds = session.total_funds or 0.0
        exposure = 0.0
        for bid, borrower in session.borrowers.items():
            exposure += max(targets.get(bid, borrower.limit), borrower.drawn, 0.0)
        return funds - exposure

    def _group_exposure(self, session: SessionState, borrower: BorrowerMemory, targets: dict[str, float]) -> float:
        total = 0.0
        for other in session.borrowers.values():
            same_group = bool(borrower.group_id and other.group_id and borrower.group_id == other.group_id)
            if other.borrower_id == borrower.borrower_id or same_group:
                total += max(targets.get(other.borrower_id, other.limit), other.drawn, 0.0)
        return total

    def _spread_idle_trims(
        self,
        session: SessionState,
        targets: dict[str, float],
        needed: float,
        *,
        healthy_only: bool = False,
        week: int = 1,
        allow_recent: bool = False,
        small_buffer: bool = False,
        include_seasonal: bool = False,
        seasonal_to_drawn: bool = False,
        low_util_only: bool = False,
    ) -> None:
        """Cut idle headroom from low-utilization names first, never through a hard floor."""
        if needed <= 1:
            return
        idle_rows: list[tuple[str, float, float, float]] = []
        for bid, borrower in session.borrowers.items():
            if borrower.stopped_trading:
                continue
            if healthy_only and self._is_stressed(borrower):
                continue
            if self._is_stressed(borrower):
                continue
            seasonal = self._is_protected_seasonal(borrower)
            if seasonal and not include_seasonal:
                continue
            if seasonal and borrower.last_trim_week is not None:
                # Do not cut the same school/coffee/oil account again.
                continue
            recently_trimmed = (
                borrower.last_trim_week is not None and borrower.last_trim_week >= week - 1
            )
            if recently_trimmed and not allow_recent:
                continue
            util = self._utilization(borrower)
            if low_util_only and util >= 0.65:
                continue
            drawn_floor = max(borrower.drawn, 0.0)
            if seasonal:
                floor = self._protected_floor(borrower)
            else:
                floor = self._safe_limit_floor(borrower)
            if borrower.drawn < 0.70 * max(borrower.peak_drawn, 1.0):
                floor = max(floor, borrower.limit)
            floor = max(floor, drawn_floor)
            idle = targets[bid] - floor
            if idle > 1:
                idle_rows.append((bid, idle, floor, util))
        idle_rows.sort(key=lambda row: (-row[1], row[3], row[0]))
        total_idle = sum(idle for _bid, idle, _floor, _util in idle_rows)
        if total_idle <= 1:
            return
        take = min(needed, total_idle)
        for bid, idle, floor, _util in idle_rows:
            share = take * (idle / total_idle)
            targets[bid] = max(floor, targets[bid] - share)

    def _rule_proposals(self, session: SessionState, week: int) -> list[LimitProposal]:
        """Hold stressed names, trim idle headroom in proportion, raise healthy names in steps."""
        proposals: list[LimitProposal] = []
        funds = session.total_funds or 0.0
        exposure = sum(b.exposure for b in session.borrowers.values())
        unallocated = session.unallocated
        if unallocated is None:
            unallocated = funds - exposure if funds > 0 else 0.0
        over_funds = (funds > 0 and exposure > funds + 1e-6) or unallocated < 0
        thin_funds = funds > 0 and unallocated < max(1200.0, 0.03 * funds)

        targets: dict[str, float] = {}
        frozen_ids: set[str] = set()
        for bid, borrower in session.borrowers.items():
            drawn_floor = max(borrower.drawn, 0.0)
            if borrower.stopped_trading:
                targets[bid] = borrower.limit
                continue
            if self._is_stressed(borrower):
                # Freeze the current limit while the borrower is still inside it.
                targets[bid] = borrower.limit
                frozen_ids.add(bid)
                continue
            if borrower.drawn < 0.70 * max(borrower.peak_drawn, 1.0) and not over_funds:
                # Do not chase a shrinking drawn balance down toward zero.
                targets[bid] = borrower.limit
                frozen_ids.add(bid)
                continue
            if self._is_protected_seasonal(borrower):
                targets[bid] = max(borrower.limit, min(self._protected_floor(borrower), borrower.opening_limit or borrower.limit))
                continue
            targets[bid] = borrower.limit

        # Free idle headroom before the book goes, or stays, over funds.
        remaining = self._remaining_unallocated(session, targets)
        if over_funds or thin_funds or remaining < 0:
            need = max(0.0, -remaining) + (800.0 if thin_funds and remaining >= 0 else 0.0)
            if week <= 2 and over_funds:
                logger.info(
                    "Week %s over funds: exposure=%.0f funds=%.0f unallocated=%s; spreading idle trims",
                    week,
                    exposure,
                    funds,
                    unallocated,
                )
            self._spread_idle_trims(
                session,
                targets,
                need,
                healthy_only=False,
                week=week,
                low_util_only=True,
            )
            remaining = self._remaining_unallocated(session, targets)
            if remaining < 0:
                # Then use remaining safe headroom on other non-seasonal names, still above the safe floor.
                self._spread_idle_trims(
                    session,
                    targets,
                    -remaining,
                    healthy_only=False,
                    week=week,
                    allow_recent=True,
                )
                remaining = self._remaining_unallocated(session, targets)
            if remaining < 0:
                # Seasonal last, and never below 80% of opening or a second cut of the same name.
                self._spread_idle_trims(
                    session,
                    targets,
                    -remaining,
                    healthy_only=False,
                    week=week,
                    allow_recent=True,
                    include_seasonal=True,
                )
                remaining = self._remaining_unallocated(session, targets)
            for bid in frozen_ids:
                borrower = session.borrowers[bid]
                targets[bid] = borrower.limit

        # Modest staged raises for healthy growing names, only inside leftover funds.
        remaining = self._remaining_unallocated(session, targets)
        if remaining > 400:
            raise_candidates = [
                borrower
                for borrower in session.borrowers.values()
                if not borrower.stopped_trading and self._is_healthy_growing(borrower)
            ]
            raise_candidates.sort(key=lambda b: b.exposure, reverse=True)
            for borrower in raise_candidates:
                if remaining <= 400:
                    break
                buffer = self._safety_buffer(borrower)
                desired = max(borrower.limit, max(borrower.drawn, 0.0) + buffer)
                step = max(200.0, 0.08 * max(borrower.limit, 1.0))
                if week in PRE_FREEZE_WEEKS and (
                    borrower.suppliers_waiting > 0 or borrower.drawn >= 0.90 * max(borrower.limit, 1.0)
                ):
                    desired = max(desired, max(borrower.drawn, 0.0) + buffer)
                    step = max(step, 0.10 * max(borrower.limit, 1.0))
                proposed = min(desired, borrower.limit + step)
                if proposed <= borrower.limit + 1:
                    continue
                cap = session.single_borrower_cap
                if cap is not None:
                    proposed = min(proposed, math.floor(float(cap)))
                if session.group_cap is not None and borrower.group_id:
                    group_now = self._group_exposure(session, borrower, targets)
                    room = session.group_cap - (group_now - max(targets[borrower.borrower_id], borrower.drawn, 0.0))
                    proposed = min(proposed, math.floor(max(room, borrower.drawn, 0.0)))
                extra = max(0.0, proposed - max(targets[borrower.borrower_id], borrower.drawn, 0.0))
                if extra <= 1 or extra > remaining - 200:
                    affordable = max(0.0, remaining - 200)
                    if affordable <= 1:
                        continue
                    proposed = min(proposed, targets[borrower.borrower_id] + affordable)
                    extra = max(0.0, proposed - max(targets[borrower.borrower_id], borrower.drawn, 0.0))
                if proposed > borrower.limit + 1 and extra <= remaining - 50:
                    targets[borrower.borrower_id] = proposed
                    remaining -= extra

        # Week 13: do not freeze a book that is still over funds.
        if week >= 13:
            remaining = self._remaining_unallocated(session, targets)
            if remaining < 0:
                self._spread_idle_trims(
                    session,
                    targets,
                    -remaining,
                    healthy_only=False,
                    week=week,
                    allow_recent=True,
                    low_util_only=True,
                )
                remaining = self._remaining_unallocated(session, targets)
            if remaining < 0:
                self._spread_idle_trims(
                    session,
                    targets,
                    -remaining,
                    healthy_only=False,
                    week=week,
                    allow_recent=True,
                )
                remaining = self._remaining_unallocated(session, targets)
            if remaining < 0:
                self._spread_idle_trims(
                    session,
                    targets,
                    -remaining,
                    healthy_only=False,
                    week=week,
                    allow_recent=True,
                    include_seasonal=True,
                )
            for bid in frozen_ids:
                targets[bid] = session.borrowers[bid].limit

        cap = session.single_borrower_cap
        if cap is not None:
            cap_floor = math.floor(float(cap))
            for bid, borrower in session.borrowers.items():
                if targets[bid] > cap_floor:
                    targets[bid] = max(max(borrower.drawn, 0.0), cap_floor)

        for bid, borrower in session.borrowers.items():
            trimming = float(targets[bid]) < float(borrower.limit)
            new_limit = as_limit_int(targets[bid], floor=trimming or over_funds)
            if cap is not None:
                new_limit = min(new_limit, as_limit_int(cap, floor=True))
            drawn_floor = as_limit_int(max(borrower.drawn, 0.0), floor=False)
            if new_limit < drawn_floor and not self._is_stressed(borrower):
                new_limit = drawn_floor
            if bid in frozen_ids or self._is_stressed(borrower):
                new_limit = as_limit_int(borrower.limit)
            if self._is_protected_seasonal(borrower):
                seasonal_floor = as_limit_int(self._protected_floor(borrower), floor=False)
                new_limit = max(new_limit, min(seasonal_floor, as_limit_int(borrower.limit)))
            if new_limit == as_limit_int(borrower.limit):
                continue
            if new_limit < borrower.limit:
                reason = f"Week {week}: trim idle headroom on {bid} toward drawn {borrower.drawn:.0f}"
            else:
                reason = f"Week {week}: staged raise for healthy {bid} above drawn {borrower.drawn:.0f}"
            proposals.append(LimitProposal(borrower_id=bid, new_limit=float(new_limit), reason=reason))
        return proposals

    def _harsh_steps_in_window(self, session: SessionState, week: int) -> int:
        start = week - HARSH_STEP_WINDOW_WEEKS + 1
        return sum(1 for step_week in session.harsh_step_weeks if start <= int(step_week) <= week)

    def _record_harsh_step(self, session: SessionState, week: int) -> None:
        session.harsh_step_weeks.append(int(week))

    def _weeks_left_before_stop(self, borrower: BorrowerMemory) -> int:
        if borrower.stopped_trading:
            return 0
        return max(0, STOP_TRADING_OVER_LIMIT_WEEKS - int(borrower.weeks_over_limit or 0))

    def _has_clear_warning_signs(self, borrower: BorrowerMemory) -> bool:
        return bool(self._warning_flags(borrower) or self._is_stressed(borrower))

    def _select_security_target(self, session: SessionState, week: int) -> str | None:
        """Register security on at most one highest-exposure stressed borrower per 4-week window."""
        if week <= 1:
            return None
        if self._harsh_steps_in_window(session, week) >= 1:
            return None
        candidates: list[BorrowerMemory] = []
        for borrower in session.borrowers.values():
            if borrower.stopped_trading or borrower.security_requested:
                continue
            clearly_failing = borrower.weeks_over_limit >= 1 or (
                borrower.suppliers_waiting > 0 and bool(self._warning_flags(borrower))
            )
            if not clearly_failing:
                continue
            if self._weeks_left_before_stop(borrower) < 2:
                continue
            candidates.append(borrower)
        if not candidates:
            return None
        candidates.sort(
            key=lambda b: (
                b.exposure,
                b.weeks_over_limit,
                b.suppliers_waiting,
            ),
            reverse=True,
        )
        return candidates[0].borrower_id

    async def _read_desk_with_retry(
        self,
        *,
        session: SessionState,
        desk: CreditDeskToolClient,
        actions: list[ActionRecord],
        week_hint: int | None = None,
    ) -> Any:
        """Read the desk, retrying briefly if the books are not open yet."""
        last_data: Any = None
        opened_once = False
        for attempt in range(1, DESK_READ_RETRY_ATTEMPTS + 1):
            try:
                last_data = await desk.credit_read_desk()
            except Exception as exc:
                self._record_action(actions, tool="credit_read_desk", args={}, error=str(exc))
                last_data = {"error": type(exc).__name__}
            else:
                not_open = is_desk_not_open(last_data)
                ok = self._record_action(
                    actions,
                    tool="credit_read_desk",
                    args={},
                    result=last_data,
                    summary="desk read" if not not_open else "desk_not_open",
                )
                if ok and not not_open:
                    update_memory_from_desk(session, last_data)
                    if session.borrowers:
                        return last_data
            if attempt < DESK_READ_RETRY_ATTEMPTS:
                if not opened_once:
                    try:
                        await desk.credit_open_desk()
                        session.desk_opened = True
                        opened_once = True
                        self._record_action(
                            actions,
                            tool="credit_open_desk",
                            args={},
                            result={"ok": True},
                            summary="reopen desk after desk_not_open",
                        )
                    except Exception as exc:
                        self._record_action(actions, tool="credit_open_desk", args={}, error=str(exc))
                await asyncio.sleep(DESK_READ_RETRY_DELAY_S)
        if last_data is not None and not is_desk_not_open(last_data):
            update_memory_from_desk(session, last_data)
        logger.warning(
            "Desk snapshot still unavailable after retries (week_hint=%s borrowers=%s)",
            week_hint,
            len(session.borrowers),
        )
        return last_data

    async def handle_tick(
        self,
        *,
        session: SessionState,
        request: DeliverRequest,
        desk: CreditDeskToolClient,
    ) -> WeeklyTickResult:
        tick_key = request.resolved_tick_key()
        actions: list[ActionRecord] = []
        guardrail_decisions: list[GuardrailDecision] = []
        tick_started = time.monotonic()

        def _over_budget() -> bool:
            elapsed = time.monotonic() - tick_started
            due = self._outlook_due_week(request, request.resolved_week() or session.current_week or 0)
            reserve = OUTLOOK_RESERVE_S if due is not None and due not in session.outlooks else 0.0
            return elapsed >= (TICK_BUDGET_S - reserve)

        run_logger = self._run_logger(session, desk)

        # Final valuation tick: call `credit_read_desk` and record who stopped trading.
        if request.is_final_valuation():
            try:
                desk_data = await self._read_desk_with_retry(
                    session=session,
                    desk=desk,
                    actions=actions,
                    week_hint=request.resolved_week() or session.current_week,
                )
                stopped = list(session.stopped_trading)
                if desk_data is not None and not is_desk_not_open(desk_data):
                    stopped = update_memory_from_desk(session, desk_data)
            except Exception as exc:
                self._record_action(actions, tool="credit_read_desk", args={}, error=str(exc))
                stopped = list(session.stopped_trading)
            result = WeeklyTickResult(
                session_id=session.session_id,
                tick_id=tick_key,
                week=request.resolved_week() or session.current_week,
                kind=request.kind,
                status="handled",
                cached=False,
                actions_taken=actions,
                guardrail_decisions=guardrail_decisions,
                stopped_trading=stopped,
                summary=f"Final valuation complete; {len(stopped)} borrower(s) stopped trading.",
            )
            run_logger.log_week({"tick": tick_key, "kind": request.kind, "actions": [a.model_dump() for a in actions]})
            return result

        # 1. Read live desk state first. Week 1 can race `credit_open_desk`.
        week_hint = request.resolved_week() or session.current_week or (len(session.processed_ticks) + 1)
        desk_data = await self._read_desk_with_retry(
            session=session,
            desk=desk,
            actions=actions,
            week_hint=week_hint,
        )
        if not session.borrowers:
            week = week_hint
            result = WeeklyTickResult(
                session_id=session.session_id,
                tick_id=tick_key,
                week=week,
                kind=request.kind,
                status="handled",
                cached=False,
                actions_taken=actions,
                guardrail_decisions=guardrail_decisions,
                stopped_trading=list(session.stopped_trading),
                summary=f"Week {week} accepted; desk snapshot unavailable.",
            )
            run_logger.log_week({"tick": tick_key, "week": week, "kind": request.kind, "actions": [a.model_dump() for a in actions]})
            return result
        week = request.resolved_week() or session.current_week or (len(session.processed_ticks) + 1)
        session.current_week = week

        # File outlooks first on weeks 2, 6, and 10 so a later read error cannot skip them.
        await self._file_outlook_if_due(
            session=session,
            request=request,
            desk=desk,
            week=week,
            actions=actions,
        )

        # 2. Read reference pages once (handbook, closed-files) and market page each week
        if not session.handbook_read:
            try:
                hb = await desk.credit_read_page("handbook")
                if self._record_action(actions, tool="credit_read_page", args={"page": "handbook"}, result=hb):
                    session.handbook_read = True
                    session.handbook_summary = _compact_text(hb)
                    run_logger.save_page("handbook", hb)
            except Exception as exc:
                self._record_action(actions, tool="credit_read_page", args={"page": "handbook"}, error=str(exc))

        if not session.closed_files_read:
            try:
                cf = await desk.credit_read_page("closed-files")
                if self._record_action(actions, tool="credit_read_page", args={"page": "closed-files"}, result=cf):
                    session.closed_files_read = True
                    session.closed_files_summary = _compact_text(cf)
                    run_logger.save_page("closed-files", cf)
            except Exception as exc:
                self._record_action(actions, tool="credit_read_page", args={"page": "closed-files"}, error=str(exc))

        try:
            mkt = await desk.credit_read_page("market")
            if self._record_action(actions, tool="credit_read_page", args={"page": "market"}, result=mkt):
                session.market_summary = _compact_text(mkt)
                run_logger.save_page("market", mkt)
                run_logger.save_page(f"market-w{week:02d}", mkt)
        except Exception as exc:
            self._record_action(actions, tool="credit_read_page", args={"page": "market"}, error=str(exc))

        # 3. Read borrower files once, then reuse the cached file for later weeks
        for bid, b in list(session.borrowers.items()):
            if _over_budget():
                break
            if not b.file_read:
                try:
                    fdata = await desk.credit_read_file(bid)
                    if self._record_action(actions, tool="credit_read_file", args={"borrower": bid}, result=fdata):
                        update_memory_from_file(session, bid, fdata)
                except Exception as exc:
                    self._record_action(actions, tool="credit_read_file", args={"borrower": bid}, error=str(exc))

        # 4. Read only the new statement weeks; never replay the whole quarter
        for bid, b in list(session.borrowers.items()):
            if _over_budget():
                break
            if b.stopped_trading or b.last_statement_week == week:
                continue
            from_week = 1 if b.last_statement_week is None else int(b.last_statement_week) + 1
            if from_week > week:
                continue
            stmt_args = {"borrower": bid, "from_week": from_week, "to_week": week}
            try:
                stmt = await desk.credit_read_statement(bid, from_week=from_week, to_week=week)
                if self._record_action(actions, tool="credit_read_statement", args=stmt_args, result=stmt):
                    update_memory_from_statement(session, bid, week, stmt)
            except Exception as exc:
                self._record_action(actions, tool="credit_read_statement", args=stmt_args, error=str(exc))

        # 5. Send credit officers (strictly max 2 per week)
        for bid in self._select_officer_targets(session, week):
            if _over_budget():
                break
            try:
                visit = await desk.credit_send_officer(bid)
                if self._record_action(
                    actions,
                    tool="credit_send_officer",
                    args={"borrower": bid},
                    result=visit,
                    summary=_compact_text(visit, max_chars=180),
                ):
                    session.officer_visits_by_week[week] = session.officer_visits_by_week.get(week, 0) + 1
                    summary = _compact_text(visit, max_chars=180)
                    session.officer_findings.append(OfficerFinding(week=week, borrower_id=bid, summary=summary))
                    session.borrowers[bid].officer_notes.append(f"w{week}: {summary}")
            except Exception as exc:
                self._record_action(actions, tool="credit_send_officer", args={"borrower": bid}, error=str(exc))

        # 6. At most one harsh step per 4-week window: register security on the single highest-risk name.
        security_target = self._select_security_target(session, week)
        if security_target and not _over_budget():
            b = session.borrowers[security_target]
            try:
                sec = await desk.credit_ask_security(
                    security_target,
                    reason=(
                        f"Week {week}: highest-risk warning signs "
                        f"({', '.join(b.risk_flags) or 'utilization'}) with "
                        f"{self._weeks_left_before_stop(b)} week(s) before stop-trading"
                    ),
                    idempotency_key=None,
                )
                if self._record_action(
                    actions,
                    tool="credit_ask_security",
                    args={"borrower": security_target},
                    result=sec,
                ):
                    b.security_requested = True
                    self._record_harsh_step(session, week)
            except Exception as exc:
                self._record_action(
                    actions,
                    tool="credit_ask_security",
                    args={"borrower": security_target},
                    error=str(exc),
                )

        # 7. Evaluate any explicit payload proposals or optional LLM proposals through deterministic guardrails
        proposals: list[LimitProposal] = []
        raw_proposals = request.payload.get("limit_proposals") if isinstance(request.payload, dict) else None
        if isinstance(raw_proposals, list):
            for p in raw_proposals:
                try:
                    proposals.append(LimitProposal.model_validate(p))
                except Exception:
                    pass
        # Limit decisions stay in the deterministic rules so stressed names are never raised.
        if not proposals:
            proposals = self._rule_proposals(session, week)
        else:
            proposals = [
                proposal
                for proposal in proposals
                if proposal.borrower_id in session.borrowers
                and not (
                    self._is_stressed(session.borrowers[proposal.borrower_id])
                    and proposal.new_limit > session.borrowers[proposal.borrower_id].limit
                )
            ]
            if not proposals:
                proposals = self._rule_proposals(session, week)

        for proposal in proposals:
            evaluation = self.guardrails.evaluate_limit_change(session=session, proposal=proposal)
            guardrail_decisions.extend(evaluation.decisions)
            if evaluation.allowed and evaluation.effective_limit is not None:
                borrower = session.borrowers[proposal.borrower_id]
                trimming = float(evaluation.effective_limit) < float(borrower.limit)
                effective_limit = as_limit_int(evaluation.effective_limit, floor=trimming)
                if session.single_borrower_cap is not None:
                    effective_limit = min(effective_limit, as_limit_int(session.single_borrower_cap, floor=True))
                harsh_cut = (
                    effective_limit < borrower.drawn
                    and borrower.limit > 0
                    and effective_limit < borrower.limit * 0.97
                )
                if harsh_cut and self._harsh_steps_in_window(session, week) >= 1:
                    continue
                if effective_limit != as_limit_int(borrower.limit):
                    limit_args = {"borrower": proposal.borrower_id, "limit": effective_limit}
                    try:
                        set_res = await desk.credit_set_limit(
                            proposal.borrower_id,
                            effective_limit,
                            reason=proposal.reason or f"Week {week} approved adjustment",
                            idempotency_key=None,
                            floor=trimming,
                        )
                    except Exception as exc:
                        self._record_action(actions, tool="credit_set_limit", args=limit_args, error=str(exc))
                        continue
                    applied = self._record_action(
                        actions,
                        tool="credit_set_limit",
                        args=limit_args,
                        result=set_res,
                        summary=f"limit update requested to {evaluation.effective_limit:.2f}",
                    )
                    if applied:
                        borrower.limit = float(effective_limit)
                        if trimming:
                            borrower.last_trim_week = week
                        if harsh_cut:
                            self._record_harsh_step(session, week)
                        actions[-1].summary = f"limit updated to {evaluation.effective_limit:.2f}"
                    else:
                        logger.warning(
                            "credit_set_limit refused for %s; recorded limit stays %.2f",
                            proposal.borrower_id,
                            borrower.limit,
                        )

        # 8. Retry outlook if the early week 2/6/10 filing missed a transient error.
        await self._file_outlook_if_due(
            session=session,
            request=request,
            desk=desk,
            week=week,
            actions=actions,
        )

        result = WeeklyTickResult(
            session_id=session.session_id,
            tick_id=tick_key,
            week=week,
            kind=request.kind,
            status="handled",
            cached=False,
            actions_taken=actions,
            guardrail_decisions=guardrail_decisions,
            stopped_trading=list(session.stopped_trading),
            summary=(
                f"Week {week} processed: {len(actions)} tool call(s), "
                f"{sum(1 for d in guardrail_decisions if d.check_refused)} guardrail intervention(s)."
            ),
        )
        run_logger.log_week(
            {
                "tick": tick_key,
                "week": week,
                "kind": request.kind,
                "actions": [a.model_dump() for a in actions],
                "limits": {bid: as_limit_int(b.limit) for bid, b in session.borrowers.items()},
                "funds": session.total_funds,
                "unallocated": session.unallocated,
            }
        )
        return result
