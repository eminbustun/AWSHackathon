"""Care pathway: triage to booked visit (AGENT_SPEC section 3.2).

A deterministic workflow with conditional routing, a bounded clarifier loop and user interrupts. The order is
clinically meaningful and the emergency branch must be certain, so routing is code. The node functions and the
case state are what the spec calls for. State lives in `Case` (persisted by the runtime between turns), so a
pathway that waits for the user resumes on a later request, even on another container. This is the "plain Python
workflow" fallback from spec section 16 (spikes 1 and 4). The same node functions can later be wrapped as
Strands Graph nodes.

Supervision:
- Per-node timeout (30 s) and whole-turn timeout (90 s). A timeout parks the pathway, which stays resumable
  for 30 minutes, and sends the `pathway_timeout` template.
- Every handoff is written to the audit table (the equivalent of a `BeforeNodeCallEvent` hook).
- `check_node` cancels any node whose precondition is false (booking nodes during an emergency) and records why.
- User questions (clarifier, widen filters, provider choice, booking confirmation) are interrupts: the node
  stores a `PendingQuestion` in the case and returns. The next message resumes it.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import timedelta

from common.case import RUNTIME, Case, PendingQuestion
from common.contracts import Card, Level, QuickReply, SearchFilters
from common.llm import LLMError
from tools.policy import check_node
from tools.runtime import Runtime, SessionContext, record_audit

from agents.booking_agent import BookingAgent
from agents.clarifier import Clarifier
from agents.emergency_response import EmergencyResponse
from agents.interaction_agent import InteractionAgent
from agents.provider_search_agent import ProviderSearchAgent
from agents.risk_adjuster import RiskAdjuster
from agents.specialty_router import SpecialtyRouter
from agents.triage_agent import TriageAgent
from agents.visit_summary_agent import VisitSummaryAgent

logger = logging.getLogger(__name__)


class NodeTimeout(Exception):
    def __init__(self, node: str):
        super().__init__(f"node {node} timed out")
        self.node = node


@dataclass
class PathwayOutcome:
    texts: list[str] = field(default_factory=list)  # user-facing text parts, in order
    waiting: bool = False  # a PendingQuestion is set
    ended: bool = False


class CarePathway:
    def __init__(
        self,
        rt: Runtime,
        *,
        triage: TriageAgent,
        clarifier: Clarifier,
        risk: RiskAdjuster,
        interaction: InteractionAgent,
        specialty: SpecialtyRouter,
        provider_search: ProviderSearchAgent,
        booking: BookingAgent,
        visit_summary: VisitSummaryAgent,
        emergency: EmergencyResponse,
    ):
        self.rt = rt
        self.triage, self.clarifier, self.risk = triage, clarifier, risk
        self.interaction, self.specialty = interaction, specialty
        self.provider_search, self.booking = provider_search, booking
        self.visit_summary, self.emergency = visit_summary, emergency
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="pathway")

    # ------------------------------------------------------------------ public entry points

    def start(self, ctx: SessionContext) -> PathwayOutcome:
        case = self._case(ctx)
        if case.emergency_lock:
            return PathwayOutcome(texts=[self.emergency.locked_reply(ctx, case)], ended=True)
        case.write(RUNTIME, "graph_state", "running")
        case.write(RUNTIME, "clarifier_rounds", 0)
        case.write(RUNTIME, "pending", None)
        return self._run(ctx, "triage")

    def is_resumable(self, case: Case) -> bool:
        if case.graph_state == "waiting_for_user" and case.pending is not None:
            anchor = case.pending.created_at
        elif case.graph_state in {"parked", "timed_out"} and case.parked_at is not None:
            anchor = case.parked_at
        else:
            return False
        return self.rt.now() - anchor <= timedelta(minutes=self.rt.settings.pathway_resume_minutes)

    def park(self, ctx: SessionContext) -> None:
        """The user changed topic. Keep the pending question, mark resumable for 30 minutes."""
        case = self._case(ctx)
        if case.graph_state == "waiting_for_user":
            case.write(RUNTIME, "graph_state", "parked")
            case.write(RUNTIME, "parked_at", self.rt.now())
            record_audit(self.rt, ctx, "care_pathway", "park", {"node": case.resume_node}, "handoff")

    def resume(self, ctx: SessionContext, message: str, message_en: str) -> PathwayOutcome:
        """The user's message answers the pending question."""
        case = self._case(ctx)
        pending = case.pending
        if case.emergency_lock:
            return PathwayOutcome(texts=[self.emergency.locked_reply(ctx, case)], ended=True)
        if pending is None or not self.is_resumable(case):
            case.write(RUNTIME, "graph_state", "cancelled")
            return PathwayOutcome(ended=True)
        case.write(RUNTIME, "graph_state", "running")
        record_audit(self.rt, ctx, "care_pathway", "resume", {"kind": pending.kind}, "handoff")

        if pending.kind == "clarify":
            return self._resume_clarify(ctx, case, pending, message, message_en)
        if pending.kind == "widen_filters":
            return self._resume_widen(ctx, case, pending, message, message_en)
        if pending.kind == "choose_option":
            return self._resume_choose(ctx, case, pending, message, message_en)
        if pending.kind == "confirm_proposal":
            # A message cannot confirm. Only the signed tap in the UI does (P3).
            case.write(RUNTIME, "graph_state", "waiting_for_user")
            text = self.rt.safety.get("confirm_in_card", case.lang)
            return PathwayOutcome(texts=[text], waiting=True)
        if pending.kind == "resume_after_timeout":
            case.write(RUNTIME, "pending", None)
            return self._run(ctx, case.resume_node or "triage")
        case.write(RUNTIME, "graph_state", "cancelled")
        return PathwayOutcome(ended=True)

    def on_committed(self, ctx: SessionContext, appointment_id: str) -> PathwayOutcome:
        """Called by the runtime after the BFF committed the booking (non-LLM). Writes the summary.

        Reminders are scheduled by the commit service and composed at send time by `reminder_agent`.
        """
        case = self._case(ctx)
        case.write(RUNTIME, "appointment_id", appointment_id)
        case.write(RUNTIME, "pending", None)
        return self._run(ctx, "summary")

    def on_slot_taken(self, ctx: SessionContext) -> PathwayOutcome:
        """Commit failed atomically because the slot was taken. Propose the next option."""
        case = self._case(ctx)
        proposal = case.booking_proposal
        option = next((o for o in case.options if proposal and o.name == proposal.provider), None)
        nxt = self.booking.next_slot_proposal(ctx, option) if option else None
        if nxt is None:
            return self._run(ctx, "provider_search")
        out = PathwayOutcome()
        self._wait_confirm(ctx, case, out)
        return out

    # ------------------------------------------------------------------ engine

    def _case(self, ctx: SessionContext) -> Case:
        assert ctx.case is not None, "the pipeline attaches the case before calling the pathway"
        return ctx.case

    def _run(self, ctx: SessionContext, node: str) -> PathwayOutcome:
        case = self._case(ctx)
        out = PathwayOutcome()
        deadline = time.monotonic() + self.rt.settings.turn_timeout_s
        steps = 0
        while node and steps < 30:  # hard stop against a routing bug
            steps += 1
            decision = check_node(ctx, node)
            if not decision.allowed:
                record_audit(self.rt, ctx, "care_pathway", node, {}, "cancelled", decision.reason)
                ctx.emit("rule_applied", "care_pathway", "node_cancelled", node=node, reason=decision.reason)
                case.write(RUNTIME, "graph_state", "emergency")
                out.ended = True
                return out
            record_audit(self.rt, ctx, "care_pathway", node, {}, "handoff")
            ctx.emit("node_entered", "care_pathway", node)
            remaining = deadline - time.monotonic()
            budget = min(self.rt.settings.node_timeout_s, remaining)
            try:
                if budget <= 0:
                    raise NodeTimeout(node)
                node = self._timed(node, lambda n=node: self._node(ctx, case, n, out), budget)
            except NodeTimeout:
                return self._timeout(ctx, case, node, out)
        if out.waiting or out.ended:
            return out
        case.write(RUNTIME, "graph_state", "done")
        out.ended = True
        return out

    def _timed(self, node: str, fn: Callable[[], str], budget: float) -> str:
        future = self._pool.submit(fn)
        try:
            return future.result(timeout=budget)
        except FutureTimeout as exc:
            future.cancel()
            raise NodeTimeout(node) from exc

    def _timeout(self, ctx: SessionContext, case: Case, node: str, out: PathwayOutcome) -> PathwayOutcome:
        """Safety node or any node timed out: stop with a safe message and offer to resume. State stays in the case."""
        record_audit(self.rt, ctx, "care_pathway", node, {}, "error", "timeout")
        case.write(RUNTIME, "graph_state", "timed_out")
        case.write(RUNTIME, "resume_node", node)
        case.write(RUNTIME, "parked_at", self.rt.now())
        case.write(
            RUNTIME,
            "pending",
            PendingQuestion(kind="resume_after_timeout", owner="care_pathway", created_at=self.rt.now()),
        )
        out.texts.append(self.rt.safety.get("pathway_timeout", case.lang))
        out.waiting = True
        return out

    # ------------------------------------------------------------------ nodes (return the next node, "" to stop)

    def _node(self, ctx: SessionContext, case: Case, node: str, out: PathwayOutcome) -> str:
        fn = getattr(self, f"_n_{node}")
        return fn(ctx, case, out)

    def _n_triage(self, ctx: SessionContext, case: Case, out: PathwayOutcome) -> str:
        final = case.clarifier_rounds >= self.rt.settings.max_clarifier_rounds
        profile = self.rt.repo.get_profile(ctx.patient_id)
        result = self.triage.run(ctx, profile, final_attempt=final)
        if result.missing and not final:
            return "clarify"
        ctx.cards.append(
            Card(type="triage", data={"level": result.level.value, "reason": result.reason, "citations": [c.model_dump() for c in result.citations]})
        )
        if result.reason:
            out.texts.append(result.reason)
        return "interaction"

    def _n_clarify(self, ctx: SessionContext, case: Case, out: PathwayOutcome) -> str:
        assert case.triage is not None
        q = self.clarifier.ask(ctx, case.triage.missing)
        if q is None:  # nothing new left to ask: decide with the cautious assumption
            case.write(RUNTIME, "clarifier_rounds", self.rt.settings.max_clarifier_rounds)
            return "triage"
        case.write(RUNTIME, "graph_state", "waiting_for_user")
        case.write(RUNTIME, "resume_node", "triage")
        out.texts.append(q.question)
        out.waiting = True
        return ""

    def _n_interaction(self, ctx: SessionContext, case: Case, out: PathwayOutcome) -> str:
        meds = [m for m in self.rt.repo.list_medications(ctx.patient_id) if m.status != "stopped"]
        if meds:  # skipped when the patient has no active medication
            try:
                self.interaction.check(ctx)
            except (LLMError, TimeoutError) as exc:
                logger.warning("interaction check failed, continuing without flags: %s", exc)
        return "risk"

    def _n_risk(self, ctx: SessionContext, case: Case, out: PathwayOutcome) -> str:
        risk = self.risk.run(ctx)
        if risk.reason:
            out.texts.append(risk.reason)
        ctx.emit("rule_applied", "risk_adjuster", "final_level", level=case.final_level.value if case.final_level else None, delta=risk.delta)
        return "emergency" if case.final_level == Level.EMERGENCY else "specialty"

    def _n_emergency(self, ctx: SessionContext, case: Case, out: PathwayOutcome) -> str:
        out.texts.append(self.emergency.respond(ctx, case, matched=["final_level_emergency"]))
        out.ended = True
        return ""

    def _n_specialty(self, ctx: SessionContext, case: Case, out: PathwayOutcome) -> str:
        result = self.specialty.run(ctx)
        if result.reason:
            out.texts.append(result.reason)
        return "provider_search"

    def _n_provider_search(self, ctx: SessionContext, case: Case, out: PathwayOutcome) -> str:
        profile = self.rt.repo.get_profile(ctx.patient_id)
        result = self.provider_search.search(ctx, profile)
        if result.options:
            ctx.cards.append(Card(type="options", data=result.model_dump(mode="json")))
            replies = [QuickReply(label=o.name[:60], value=o.provider_id) for o in result.options]
            q = self.clarifier.ask_custom(
                ctx,
                kind="choose_option",
                field="provider",
                instruction="ask which of the listed providers the patient prefers",
                replies=replies,
            )
            case.write(RUNTIME, "graph_state", "waiting_for_user")
            case.write(RUNTIME, "resume_node", "booking")
            out.texts.append(q.question)
            out.waiting = True
            return ""
        if result.relaxed:
            # Suggest one relaxation at a time, in priority order. Never relax silently.
            first = result.relaxed[0]
            replies = [
                QuickReply(label=self.rt.safety.get("label_yes", case.lang), value=first.filter),
                QuickReply(label=self.rt.safety.get("label_no", case.lang), value="no"),
            ]
            q = self.clarifier.ask_custom(
                ctx,
                kind="widen_filters",
                field=first.filter,
                instruction=(
                    f"no provider matched. Ask whether to change {first.filter} from {first.from_value} to "
                    f"{first.to_value}, which would match {first.would_match} option(s)"
                ),
                replies=replies,
                context={"relaxation": first.model_dump(mode="json")},
            )
            case.write(RUNTIME, "graph_state", "waiting_for_user")
            case.write(RUNTIME, "resume_node", "provider_search")
            out.texts.append(q.question)
            out.waiting = True
            return ""
        out.texts.append(self.rt.safety.get("no_providers", case.lang))
        out.ended = True
        case.write(RUNTIME, "graph_state", "done")
        return ""

    def _n_booking(self, ctx: SessionContext, case: Case, out: PathwayOutcome) -> str:
        chosen = case.pending.context.get("provider_id") if case.pending else None
        option = next((o for o in case.options if o.provider_id == chosen), None)
        if option is None:
            return "provider_search"
        self.booking.propose_chosen(ctx, option)
        return self._wait_confirm(ctx, case, out)

    def _wait_confirm(self, ctx: SessionContext, case: Case, out: PathwayOutcome | None = None) -> str:
        text = self.rt.safety.get("confirm_in_card", case.lang)
        case.write(
            RUNTIME,
            "pending",
            PendingQuestion(
                kind="confirm_proposal",
                owner="care_pathway",
                question=text,
                context={"proposal_id": case.booking_proposal.proposal_id if case.booking_proposal else ""},
                created_at=self.rt.now(),
            ),
        )
        case.write(RUNTIME, "graph_state", "waiting_for_user")
        case.write(RUNTIME, "resume_node", "summary")
        if out is not None:
            out.texts.append(text)
            out.waiting = True
        return ""

    def _n_summary(self, ctx: SessionContext, case: Case, out: PathwayOutcome) -> str:
        summary, record = self.visit_summary.build(ctx)
        case.write(RUNTIME, "summary_id", record.summary_id)
        ctx.cards.append(Card(type="summary", data=summary.model_dump(mode="json")))
        out.texts.append(summary.disclaimer)
        return ""  # reminders are scheduled by the commit service and composed at send time

    # ------------------------------------------------------------------ resume handlers

    def _resume_clarify(self, ctx, case, pending, message, message_en) -> PathwayOutcome:  # noqa: ANN001
        if pending.field == "red_flags" and pending.quick_replies:
            choice = self.clarifier.interpret(ctx, pending, message, message_en)
            if choice == "yes":
                case.write(RUNTIME, "sentinel_emergency", True)
                return self._run(ctx, "emergency")  # a confirmed red flag goes straight to the emergency branch
        self.clarifier.record_answer(ctx, pending, message_en)
        case.write(RUNTIME, "pending", None)
        return self._run(ctx, "triage")

    def _resume_widen(self, ctx, case, pending, message, message_en) -> PathwayOutcome:  # noqa: ANN001
        choice = self.clarifier.interpret(ctx, pending, message, message_en)
        if choice in (None, "no"):
            case.write(RUNTIME, "pending", None)
            case.write(RUNTIME, "graph_state", "done")
            return PathwayOutcome(texts=[self.rt.safety.get("no_providers", case.lang)], ended=True)
        r = pending.context["relaxation"]
        f = case.filters.model_copy()
        if r["filter"] == "distance_km":
            f = f.model_copy(update={"distance_km": float(r["to_value"])})
        elif r["filter"] == "window":
            f = f.model_copy(update={"window_hours": int(r["to_value"].rstrip("h"))})
        elif r["filter"] == "insurance":
            f = f.model_copy(update={"any_insurance": True})
        case.write(RUNTIME, "filters", SearchFilters.model_validate(f.model_dump()))
        case.write(RUNTIME, "pending", None)
        return self._run(ctx, "provider_search")

    def _resume_choose(self, ctx, case, pending, message, message_en) -> PathwayOutcome:  # noqa: ANN001
        choice = self.clarifier.interpret(ctx, pending, message, message_en)
        if choice is None:  # unclear: ask again with the same options, no state change
            case.write(RUNTIME, "graph_state", "waiting_for_user")
            return PathwayOutcome(texts=[pending.question], waiting=True)
        ctx_pending = pending.model_copy(update={"context": {"provider_id": choice}})
        case.write(RUNTIME, "pending", ctx_pending)
        return self._run(ctx, "booking")

