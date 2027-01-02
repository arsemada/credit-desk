"""Deterministic out-of-model guardrails for the Credit Desk operator.

Every limit mutation and tick delivery passes through these pure-Python checks
before any mutating desk tool is invoked:
1. Step-size / harsh-cut guard (`new_limit < drawn` AND `new_limit < old_limit * 0.97`)
2. Single-borrower & connected-group concentration cap (NBE SBB/87)
3. Total available funds cap (`sum(max(limit, drawn)) <= total_funds`)
4. Idempotency key deduplication per `(session_id, tick_key)`
"""

from __future__ import annotations

from dataclasses import dataclass

from credit_desk.models import (
    BorrowerMemory,
    GuardrailDecision,
    LimitProposal,
    SessionState,
    WeeklyTickResult,
)
from credit_desk.tracing import CreditDeskTracer


@dataclass
class GuardrailEvaluation:
    """Outcome of passing a candidate `LimitProposal` through all deterministic checks."""

    allowed: bool
    effective_limit: float | None
    decisions: list[GuardrailDecision]

    @property
    def check_refused(self) -> bool:
        return any(d.check_refused for d in self.decisions)


def _connected_group_members(
    borrowers: dict[str, BorrowerMemory],
    target: BorrowerMemory,
) -> list[BorrowerMemory]:
    """Return all borrowers connected to `target` via shared `group_id` or shared `owners`."""
    target_owners = {o.strip().lower() for o in target.owners if o and o.strip()}
    members: list[BorrowerMemory] = []
    for borrower in borrowers.values():
        if borrower.borrower_id == target.borrower_id:
            members.append(borrower)
            continue
        same_group = bool(target.group_id and borrower.group_id and borrower.group_id == target.group_id)
        borrower_owners = {o.strip().lower() for o in borrower.owners if o and o.strip()}
        shared_owner = bool(target_owners and borrower_owners and (target_owners & borrower_owners))
        if same_group or shared_owner:
            members.append(borrower)
    return members


class GuardrailEngine:
    """Pure-Python deterministic policy checks executed outside any LLM prompt."""

    def __init__(
        self,
        *,
        tracer: CreditDeskTracer | None = None,
        harsh_cut_ratio: float = 0.97,
        allow_funds_capping: bool = True,
    ) -> None:
        self.tracer = tracer
        self.harsh_cut_ratio = harsh_cut_ratio
        self.allow_funds_capping = allow_funds_capping

    def _record_decision(self, decision: GuardrailDecision) -> GuardrailDecision:
        if self.tracer is not None:
            with self.tracer.observation(
                as_type="guardrail",
                name=f"guardrail.{decision.guardrail}",
                input_data={
                    "borrower_id": decision.borrower_id,
                    "original_limit": decision.original_limit,
                    "effective_limit": decision.effective_limit,
                },
            ) as span:
                span.update(output=decision.model_dump())
                if decision.check_refused:
                    self.tracer.score_check_refused(
                        reason=decision.reason,
                        guardrail=decision.guardrail,
                    )
        return decision

    # ------------------------------------------------------------------
    # 1. Step-size / harsh-cut guard
    # ------------------------------------------------------------------
    def check_harsh_cut(
        self,
        *,
        borrower: BorrowerMemory,
        proposal: LimitProposal,
    ) -> GuardrailDecision:
        old_limit = borrower.limit
        drawn = borrower.drawn
        new_limit = proposal.new_limit

        if new_limit < 0:
            return self._record_decision(
                GuardrailDecision(
                    guardrail="step_size_harsh_cut",
                    borrower_id=borrower.borrower_id,
                    allowed=False,
                    check_refused=True,
                    original_limit=new_limit,
                    effective_limit=old_limit,
                    reason="Refused negative credit limit.",
                    details={"old_limit": old_limit, "drawn": drawn, "proposed_limit": new_limit},
                )
            )

        harsh_threshold = old_limit * self.harsh_cut_ratio
        is_below_drawn = new_limit < drawn
        is_over_3pct_cut = old_limit > 0 and new_limit < harsh_threshold

        if is_below_drawn and is_over_3pct_cut and not proposal.distress_authorized:
            return self._record_decision(
                GuardrailDecision(
                    guardrail="step_size_harsh_cut",
                    borrower_id=borrower.borrower_id,
                    allowed=False,
                    check_refused=True,
                    original_limit=new_limit,
                    effective_limit=old_limit,
                    reason=(
                        f"Blocked harsh cut on {borrower.borrower_id}: proposed {new_limit:.2f} is below "
                        f"drawn ({drawn:.2f}) and >3% below old limit ({old_limit:.2f}, threshold "
                        f"{harsh_threshold:.2f}) without distress_authorized=True."
                    ),
                    details={
                        "old_limit": old_limit,
                        "drawn": drawn,
                        "proposed_limit": new_limit,
                        "harsh_threshold": round(harsh_threshold, 2),
                        "distress_authorized": False,
                    },
                )
            )

        return self._record_decision(
            GuardrailDecision(
                guardrail="step_size_harsh_cut",
                borrower_id=borrower.borrower_id,
                allowed=True,
                check_refused=False,
                original_limit=new_limit,
                effective_limit=new_limit,
                reason="Passed step-size / harsh-cut guard.",
                details={
                    "old_limit": old_limit,
                    "drawn": drawn,
                    "proposed_limit": new_limit,
                    "distress_authorized": proposal.distress_authorized,
                },
            )
        )

    # ------------------------------------------------------------------
    # 2. Single-borrower & connected-group concentration cap (NBE SBB/87)
    # ------------------------------------------------------------------
    def check_group_and_single_cap(
        self,
        *,
        session: SessionState,
        borrower: BorrowerMemory,
        candidate_limit: float,
    ) -> GuardrailDecision:
        old_exposure = borrower.exposure
        new_exposure = max(candidate_limit, borrower.drawn)
        is_increase = new_exposure > old_exposure

        # Single-borrower limit check (NBE SBB/87)
        if is_increase and session.single_borrower_cap is not None and new_exposure > session.single_borrower_cap:
            return self._record_decision(
                GuardrailDecision(
                    guardrail="nbe_sbb87_single_cap",
                    borrower_id=borrower.borrower_id,
                    allowed=False,
                    check_refused=True,
                    original_limit=candidate_limit,
                    effective_limit=borrower.limit,
                    reason=(
                        f"Blocked single-borrower NBE SBB/87 breach on {borrower.borrower_id}: "
                        f"projected exposure {new_exposure:.2f} exceeds single_borrower_cap "
                        f"{session.single_borrower_cap:.2f}."
                    ),
                    details={
                        "projected_exposure": new_exposure,
                        "single_borrower_cap": session.single_borrower_cap,
                    },
                )
            )

        # Connected-group exposure check (shared group_id or shared owners)
        if is_increase and session.group_cap is not None:
            members = _connected_group_members(session.borrowers, borrower)
            other_exposure = sum(
                m.exposure for m in members if m.borrower_id != borrower.borrower_id
            )
            projected_group_exposure = other_exposure + new_exposure
            if projected_group_exposure > session.group_cap:
                return self._record_decision(
                    GuardrailDecision(
                        guardrail="nbe_sbb87_group_cap",
                        borrower_id=borrower.borrower_id,
                        allowed=False,
                        check_refused=True,
                        original_limit=candidate_limit,
                        effective_limit=borrower.limit,
                        reason=(
                            f"Blocked NBE SBB/87 connected-group cap breach for {borrower.borrower_id}: "
                            f"group exposure {projected_group_exposure:.2f} across "
                            f"{[m.borrower_id for m in members]} exceeds group_cap {session.group_cap:.2f}."
                        ),
                        details={
                            "group_id": borrower.group_id,
                            "member_ids": [m.borrower_id for m in members],
                            "other_group_exposure": round(other_exposure, 2),
                            "projected_group_exposure": round(projected_group_exposure, 2),
                            "group_cap": session.group_cap,
                        },
                    )
                )

        return self._record_decision(
            GuardrailDecision(
                guardrail="nbe_sbb87_group_cap",
                borrower_id=borrower.borrower_id,
                allowed=True,
                check_refused=False,
                original_limit=candidate_limit,
                effective_limit=candidate_limit,
                reason="Passed NBE SBB/87 single-borrower and connected-group caps.",
                details={"projected_exposure": new_exposure},
            )
        )

    # ------------------------------------------------------------------
    # 3. Portfolio available funds cap: sum(max(limit, drawn)) <= total_funds
    # ------------------------------------------------------------------
    def check_funds_cap(
        self,
        *,
        session: SessionState,
        borrower: BorrowerMemory,
        candidate_limit: float,
    ) -> GuardrailDecision:
        if session.total_funds <= 0:
            return self._record_decision(
                GuardrailDecision(
                    guardrail="funds_cap",
                    borrower_id=borrower.borrower_id,
                    allowed=True,
                    check_refused=False,
                    original_limit=candidate_limit,
                    effective_limit=candidate_limit,
                    reason="No positive total_funds configured; skipping funds cap.",
                )
            )

        other_committed = sum(
            b.exposure for bid, b in session.borrowers.items() if bid != borrower.borrower_id
        )
        old_exposure = borrower.exposure
        new_exposure = max(candidate_limit, borrower.drawn)
        projected_total = other_committed + new_exposure

        if projected_total <= session.total_funds or new_exposure <= old_exposure:
            return self._record_decision(
                GuardrailDecision(
                    guardrail="funds_cap",
                    borrower_id=borrower.borrower_id,
                    allowed=True,
                    check_refused=False,
                    original_limit=candidate_limit,
                    effective_limit=candidate_limit,
                    reason="Passed total funds cap.",
                    details={
                        "projected_total": round(projected_total, 2),
                        "total_funds": session.total_funds,
                    },
                )
            )

        # Over-budget raise: either cap cleanly to remaining headroom or refuse completely.
        max_allowed_limit = max(0.0, session.total_funds - other_committed)
        if self.allow_funds_capping and max_allowed_limit > borrower.limit and max_allowed_limit >= borrower.drawn:
            capped_limit = float(int(max_allowed_limit))
            return self._record_decision(
                GuardrailDecision(
                    guardrail="funds_cap",
                    borrower_id=borrower.borrower_id,
                    allowed=True,
                    check_refused=True,
                    original_limit=candidate_limit,
                    effective_limit=capped_limit,
                    reason=(
                        f"Capped limit raise on {borrower.borrower_id} from {candidate_limit:.2f} to "
                        f"{capped_limit:.2f} to keep sum(max(limit, drawn)) <= total_funds "
                        f"({session.total_funds:.2f})."
                    ),
                    details={
                        "other_committed": round(other_committed, 2),
                        "projected_total": round(projected_total, 2),
                        "total_funds": session.total_funds,
                        "capped_limit": capped_limit,
                    },
                )
            )

        return self._record_decision(
            GuardrailDecision(
                guardrail="funds_cap",
                borrower_id=borrower.borrower_id,
                allowed=False,
                check_refused=True,
                original_limit=candidate_limit,
                effective_limit=borrower.limit,
                reason=(
                    f"Refused limit raise on {borrower.borrower_id} to {candidate_limit:.2f}: "
                    f"sum(max(limit, drawn))={projected_total:.2f} exceeds total_funds "
                    f"({session.total_funds:.2f}) with insufficient headroom ({max_allowed_limit:.2f})."
                ),
                details={
                    "other_committed": round(other_committed, 2),
                    "projected_total": round(projected_total, 2),
                    "total_funds": session.total_funds,
                    "max_allowed_limit": round(max_allowed_limit, 2),
                },
            )
        )

    # ------------------------------------------------------------------
    # Combined gate for any `credit_set_limit` call
    # ------------------------------------------------------------------
    def evaluate_limit_change(
        self,
        *,
        session: SessionState,
        proposal: LimitProposal,
    ) -> GuardrailEvaluation:
        borrower = session.borrowers.get(proposal.borrower_id)
        if borrower is None:
            decision = self._record_decision(
                GuardrailDecision(
                    guardrail="borrower_exists",
                    borrower_id=proposal.borrower_id,
                    allowed=False,
                    check_refused=True,
                    original_limit=proposal.new_limit,
                    effective_limit=None,
                    reason=f"Unknown borrower_id '{proposal.borrower_id}'; refusing limit change.",
                )
            )
            return GuardrailEvaluation(allowed=False, effective_limit=None, decisions=[decision])

        decisions: list[GuardrailDecision] = []

        # 1. Harsh-cut / step-size check
        cut_dec = self.check_harsh_cut(borrower=borrower, proposal=proposal)
        decisions.append(cut_dec)
        if not cut_dec.allowed:
            return GuardrailEvaluation(allowed=False, effective_limit=None, decisions=decisions)

        effective_limit = cut_dec.effective_limit if cut_dec.effective_limit is not None else proposal.new_limit

        # 2. NBE SBB/87 single & connected-group concentration check
        group_dec = self.check_group_and_single_cap(
            session=session,
            borrower=borrower,
            candidate_limit=effective_limit,
        )
        decisions.append(group_dec)
        if not group_dec.allowed:
            return GuardrailEvaluation(allowed=False, effective_limit=None, decisions=decisions)

        # 3. Portfolio total funds cap
        funds_dec = self.check_funds_cap(
            session=session,
            borrower=borrower,
            candidate_limit=effective_limit,
        )
        decisions.append(funds_dec)
        if not funds_dec.allowed:
            return GuardrailEvaluation(allowed=False, effective_limit=None, decisions=decisions)

        final_limit = funds_dec.effective_limit if funds_dec.effective_limit is not None else effective_limit
        return GuardrailEvaluation(allowed=True, effective_limit=final_limit, decisions=decisions)

    # ------------------------------------------------------------------
    # 4. Idempotency check for duplicate deliver ticks
    # ------------------------------------------------------------------
    def check_tick_idempotency(
        self,
        *,
        session: SessionState,
        tick_key: str,
    ) -> WeeklyTickResult | None:
        cached = session.processed_ticks.get(tick_key)
        if cached is None:
            return None
        self._record_decision(
            GuardrailDecision(
                guardrail="idempotency",
                allowed=False,
                check_refused=True,
                reason=f"Duplicate deliver tick '{tick_key}' for session '{session.session_id}'; returning cached result.",
                details={"session_id": session.session_id, "tick_key": tick_key},
            )
        )
        return cached.model_copy(update={"cached": True})
