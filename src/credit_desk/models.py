"""Pydantic models for the operator@1.1.0 contract, weekly memory, and guardrails."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _week_from_tick_label(raw: Any) -> int | None:
    """Parse week numbers from Sim Hours tick ids such as `CD-W01`."""
    if raw is None:
        return None
    text = str(raw).strip().upper()
    if not text:
        return None
    if text in {"CD-END", "END", "CD_END"}:
        return 13
    marker = "CD-W"
    if marker in text:
        tail = text.split(marker, 1)[1]
        digits = "".join(ch for ch in tail if ch.isdigit())
        if digits:
            try:
                return int(digits)
            except ValueError:
                return None
    return None


# ---------------------------------------------------------------------------
# Guardrail & weekly memory models
# ---------------------------------------------------------------------------


class GuardrailDecision(BaseModel):
    """Structured result of a single deterministic guardrail check."""

    guardrail: str
    borrower_id: str | None = None
    allowed: bool
    check_refused: bool = False
    original_limit: float | None = None
    effective_limit: float | None = None
    reason: str
    details: dict[str, Any] = Field(default_factory=dict)


class LimitProposal(BaseModel):
    """Candidate limit adjustment proposed before deterministic guardrail enforcement."""

    borrower_id: str
    new_limit: float
    reason: str = ""
    distress_authorized: bool = False
    distress_reason: str | None = None


class BorrowerMemory(BaseModel):
    """Compact per-borrower weekly state (replaces raw statement histories)."""

    borrower_id: str
    name: str = ""
    sector: str = ""
    group_id: str | None = None
    owners: list[str] = Field(default_factory=list)
    limit: float = 0.0
    drawn: float = 0.0
    status: str = "active"
    stopped_trading: bool = False
    security_requested: bool = False
    security_status: str | None = None
    last_statement_week: int | None = None
    last_statement_summary: str = ""
    risk_flags: list[str] = Field(default_factory=list)
    suppliers: list[str] = Field(default_factory=list)
    buyers: list[str] = Field(default_factory=list)
    officer_notes: list[str] = Field(default_factory=list)
    file_notes: str = ""
    weeks_over_limit: int = 0
    suppliers_waiting: float = 0.0
    peak_drawn: float = 0.0
    opening_limit: float = 0.0
    last_trim_week: int | None = None
    file_read: bool = False

    @property
    def exposure(self) -> float:
        """Committed exposure under the funds and concentration rules: max(limit, drawn)."""
        return max(self.limit, self.drawn)


class OfficerFinding(BaseModel):
    week: int
    borrower_id: str
    summary: str


class OutlookRecord(BaseModel):
    week: int
    outlook: dict[str, Any]
    filed_at: str = Field(default_factory=utc_now_iso)


class ActionRecord(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    ok: bool = True
    summary: str = ""


class WeeklyTickResult(BaseModel):
    """Cached result returned for a processed deliver tick (enables strict idempotency)."""

    session_id: str
    tick_id: str
    week: int | None = None
    kind: str = "tick"
    status: Literal["handled", "deferred", "rejected"] = "handled"
    cached: bool = False
    actions_taken: list[ActionRecord] = Field(default_factory=list)
    guardrail_decisions: list[GuardrailDecision] = Field(default_factory=list)
    stopped_trading: list[str] = Field(default_factory=list)
    summary: str = ""


class SessionState(BaseModel):
    """Compact per-session memory kept across weekly ticks.

    The bearer run token is stored in a PrivateAttr so it never appears in
    `.model_dump()`, `repr()`, JSON responses, logs, or traces.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    session_id: str
    run_id: str
    tool_base_url: str
    tool_transport: Literal["mcp", "rest", "mock"] = "mcp"
    mode: Literal["practice", "graded"] = "practice"
    state: Literal["running", "stopped", "failed"] = "running"
    started_at: str = Field(default_factory=utc_now_iso)
    stopped_at: str | None = None
    current_week: int = 0
    total_funds: float = 0.0
    bank_capital: float | None = None
    single_borrower_cap: float | None = None
    group_cap: float | None = None
    unallocated: float | None = None
    desk_opened: bool = False
    handbook_read: bool = False
    closed_files_read: bool = False
    handbook_summary: str = ""
    closed_files_summary: str = ""
    market_summary: str = ""
    borrowers: dict[str, BorrowerMemory] = Field(default_factory=dict)
    trade_credit_links: list[dict[str, str]] = Field(default_factory=list)
    officer_findings: list[OfficerFinding] = Field(default_factory=list)
    officer_visits_by_week: dict[int, int] = Field(default_factory=dict)
    outlooks: dict[int, OutlookRecord] = Field(default_factory=dict)
    harsh_step_weeks: list[int] = Field(default_factory=list)
    stopped_trading: list[str] = Field(default_factory=list)
    processed_ticks: dict[str, WeeklyTickResult] = Field(default_factory=dict)
    trace_id: str | None = None
    last_error: str | None = None

    _token: str = PrivateAttr(default="")

    def set_token(self, token: str) -> None:
        self._token = token or ""

    def get_token(self) -> str:
        return self._token

    def compact_snapshot(self) -> dict[str, Any]:
        """Return a token-free, compact memory summary safe for status/logging."""
        total_exposure = sum(b.exposure for b in self.borrowers.values())
        return {
            "session_id": self.session_id,
            "run_id": self.run_id,
            "mode": self.mode,
            "state": self.state,
            "current_week": self.current_week,
            "total_funds": self.total_funds,
            "total_exposure": round(total_exposure, 2),
            "borrower_count": len(self.borrowers),
            "processed_ticks": len(self.processed_ticks),
            "outlooks_filed": sorted(self.outlooks.keys()),
            "stopped_trading": list(self.stopped_trading),
            "desk_opened": self.desk_opened,
        }


# ---------------------------------------------------------------------------
# operator@1.1.0 contract request / response models
# ---------------------------------------------------------------------------


class DescribeResponse(BaseModel):
    """Health/`describe` answer for operator@1.1.0.

    1.1.0 keeps the 1.0.0 describe fields and adds `capabilities` including `turns`.
    Extra keys can fail a strict output schema or health equality check.
    """

    model_config = ConfigDict(extra="forbid")

    contract_version: str = "1"
    name: str
    version: str
    contract: str = "operator"
    capabilities: list[str] = Field(default_factory=lambda: ["turns"])


class StartSessionRequest(BaseModel):
    """Flexible start_session payload supporting both Sim Hours' start envelope and direct calls."""

    model_config = ConfigDict(extra="allow")

    session_id: str | None = None
    run_id: str | None = None
    invocation_id: str | None = None
    tool_base_url: str | None = None
    token: str | None = None
    mode: str | None = None
    mcp: dict[str, Any] | None = None
    world: dict[str, Any] | None = None
    scenario: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    total_funds: float | None = None
    single_borrower_cap: float | None = None
    group_cap: float | None = None

    def resolved_run_id(self) -> str:
        return self.run_id or self.session_id or self.invocation_id or "local-run"

    def resolved_session_id(self) -> str:
        return self.session_id or self.run_id or self.invocation_id or "local-session"

    def resolved_mode(self) -> Literal["practice", "graded"]:
        raw = (self.mode or "").strip().lower()
        if not raw and isinstance(self.scenario, dict):
            raw = str(self.scenario.get("mode", "")).strip().lower()
        if raw in {"graded", "ranked", "eval", "evaluation"}:
            return "graded"
        return "practice"

    def resolved_tool_base_url(self) -> str:
        if self.tool_base_url:
            return self.tool_base_url.strip()
        if isinstance(self.mcp, dict) and self.mcp.get("url"):
            return str(self.mcp["url"]).strip()
        if isinstance(self.world, dict):
            if self.world.get("mcp_url"):
                return str(self.world["mcp_url"]).strip()
            w_mcp = self.world.get("mcp")
            if isinstance(w_mcp, dict) and w_mcp.get("url"):
                return str(w_mcp["url"]).strip()
        return ""

    def resolved_token(self) -> str:
        if self.token:
            return self.token.strip()
        for container in (self.mcp, (self.world or {}).get("mcp") if isinstance(self.world, dict) else None):
            if isinstance(container, dict):
                headers = container.get("headers") or {}
                if isinstance(headers, dict):
                    auth = headers.get("Authorization") or headers.get("authorization") or ""
                    if isinstance(auth, str) and auth.lower().startswith("bearer "):
                        return auth[7:].strip()
                if container.get("token"):
                    return str(container["token"]).strip()
        extra = self.model_extra or {}
        if extra.get("operator_token"):
            return str(extra["operator_token"]).strip()
        if isinstance(self.world, dict):
            for key in ("operator_token", "token", "app_token", "run_token", "factory_token"):
                if self.world.get(key):
                    return str(self.world[key]).strip()
        return ""


class StartSessionResponse(BaseModel):
    """Public `start_session` answer. Extra desk fields stay in session memory."""

    model_config = ConfigDict(extra="forbid")

    accepted: bool = True
    turn: Literal["done", "open"] | None = None


class DeliverRequest(BaseModel):
    """Flexible deliver payload supporting Sim Hours' weekly/valuation ticks and direct calls."""

    model_config = ConfigDict(extra="allow")

    session_id: str | None = None
    run_id: str | None = None
    request_id: str | None = None
    event_id: str | None = None
    tick_id: str | None = None
    kind: str = "week_tick"
    week: int | None = None
    virtual_now: Any = None
    payload: dict[str, Any] = Field(default_factory=dict)

    def resolved_session_id(self) -> str:
        if self.session_id:
            return self.session_id
        if self.run_id:
            return self.run_id
        if isinstance(self.payload, dict) and self.payload.get("session_id"):
            return str(self.payload["session_id"])
        return ""

    def resolved_week(self) -> int | None:
        if self.week is not None:
            return int(self.week)
        if isinstance(self.payload, dict):
            for key in ("week", "week_number", "tick_week"):
                val = self.payload.get(key)
                if val is not None:
                    try:
                        return int(val)
                    except (TypeError, ValueError):
                        pass
        for raw in (self.tick_id, self.event_id, self.request_id, self.kind):
            parsed = _week_from_tick_label(raw)
            if parsed is not None:
                return parsed
        return None

    def resolved_tick_key(self) -> str:
        if self.tick_id:
            return str(self.tick_id)
        if self.request_id:
            return str(self.request_id)
        if self.event_id:
            return str(self.event_id)
        week = self.resolved_week()
        if week is not None:
            return f"{self.kind}:week-{week}"
        if self.virtual_now is not None:
            return f"{self.kind}:{self.virtual_now}"
        return f"{self.kind}:default"

    def is_final_valuation(self) -> bool:
        labels = " ".join(
            str(part or "")
            for part in (self.kind, self.tick_id, self.event_id, self.request_id)
        ).lower()
        if "cd-end" in labels or labels.strip() in {"end", "cd_end"}:
            return True
        kind_l = (self.kind or "").lower()
        if any(tok in kind_l for tok in ("valuation", "final", "quarter_end", "settlement")):
            return True
        if isinstance(self.payload, dict):
            if self.payload.get("final") or self.payload.get("is_final") or self.payload.get("valuation"):
                return True
            phase = str(self.payload.get("phase", "")).lower()
            if "valuation" in phase or "final" in phase:
                return True
        return False


class DeliverResponse(BaseModel):
    """Public `deliver` answer for operator@1.1.0.

    operator@1.0.0 returns `event_id`, `status`, and `summary`. 1.1.0 may add
    optional `turn`. Internal tick details stay in session memory.
    """

    model_config = ConfigDict(extra="forbid")

    event_id: str
    status: Literal["handled", "deferred", "ignored"] = "handled"
    summary: str = ""
    turn: Literal["done", "open"] | None = None


class StatusRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: str | None = None
    run_id: str | None = None


class StatusResponse(BaseModel):
    """Public `status` answer for operator@1.1.0.

    Sim Hours checks this against the contract output schema. Extra desk fields
    stay in the local session snapshot, not in this tool reply.
    """

    ok: bool = True
    state: Literal["idle", "working", "stopped"]
    run_id: str


class StopRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: str | None = None
    run_id: str | None = None
    reason: str | None = None


class StopResponse(BaseModel):
    """Public `stop` answer. Extra run details stay in the session summary."""

    model_config = ConfigDict(extra="forbid")

    stopped: bool = True
