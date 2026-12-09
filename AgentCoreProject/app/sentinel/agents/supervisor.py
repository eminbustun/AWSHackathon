"""Agent 5: `supervisor`. Routes open-ended requests to specialists (agents as tools, spec 3.3).

It has no data tools and no write tools. Each specialist runs with a clean context per call and receives
only the fields it needs. Specialist results come back as JSON. Cards (confirmation, options, interaction)
are added to the session by the runtime from structured data, never written by the model. The supervisor
does not triage and does not answer clinical questions itself: for a symptom report it calls
`start_care_pathway`, and the turn pipeline then runs the care pathway.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from strands import tool

from common.contracts import Card, SupervisorReply
from common.llm import LLMError
from tools.policy import PolicyHook
from tools.runtime import Runtime, SessionContext, record_audit
from tools.toolbox import PermissionDenied, ToolError

from .base import BaseAgent
from .booking_agent import BookingAgent
from .interaction_agent import InteractionAgent
from .med_chat_agent import MedChatAgent
from .med_photo_agent import MedPhotoAgent
from .profile_agent import ProfileAgent
from .provider_search_agent import ProviderSearchAgent
from .visit_summary_agent import VisitSummaryAgent

logger = logging.getLogger(__name__)


def _dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


class Supervisor(BaseAgent):
    agent_id = "supervisor"
    tier = "standard"
    temperature = 0.3
    guardrail = True

    def __init__(
        self,
        rt: Runtime,
        *,
        profile: ProfileAgent,
        med_photo: MedPhotoAgent,
        med_chat: MedChatAgent,
        interaction: InteractionAgent,
        booking: BookingAgent,
        provider_search: ProviderSearchAgent,
        visit_summary: VisitSummaryAgent,
    ):
        super().__init__(rt)
        self.profile, self.med_photo, self.med_chat = profile, med_photo, med_chat
        self.interaction, self.booking = interaction, booking
        self.provider_search, self.visit_summary = provider_search, visit_summary

    # ------------------------------------------------------------------ run

    def handle(
        self,
        ctx: SessionContext,
        message: str,
        message_en: str,
        intent_hint: dict[str, Any],
    ) -> SupervisorReply:
        tools = self._tools(ctx, message, message_en)
        return self.call_llm(
            ctx,
            SupervisorReply,
            tools=tools,
            message=message,
            message_en=message_en,
            intent_hint=intent_hint,
            lang=ctx.lang,
            attachments=len(ctx.attachments),
        )

    # ------------------------------------------------------------------ tools

    def _guarded(self, ctx: SessionContext, name: str, fn: Callable[[], Any]) -> dict[str, Any]:
        """Run a specialist. Denials and expected failures become an error the model can explain."""
        from tools.policy import check_tool_call

        decision = check_tool_call(self.rt, ctx, self.agent_id, name, {})
        if not decision.allowed:
            record_audit(self.rt, ctx, self.agent_id, name, {}, "cancelled", decision.reason)
            return {"ok": False, "error": f"not allowed: {decision.reason}"}
        record_audit(self.rt, ctx, self.agent_id, name, {}, "handoff")
        ctx.emit("handoff", self.agent_id, name)
        try:
            return {"ok": True, "result": fn()}
        except (ToolError, PermissionDenied, LLMError, LookupError, ValueError) as exc:
            logger.warning("specialist %s failed: %s", name, exc)
            return {"ok": False, "error": "specialist could not complete the request"}

    def _tools(self, ctx: SessionContext, message: str, message_en: str) -> list[Any]:
        sup = self

        @tool
        def profile_agent(request: str) -> dict[str, Any]:
            """View, edit, export or delete the patient's profile data. Edits and deletions become proposals the user must confirm.

            Args:
                request: What the patient asked for, in their words.
            """
            return sup._guarded(ctx, "profile_agent", lambda: _dump(sup.profile.handle(ctx, request, message_en)))

        @tool
        def med_chat_agent() -> dict[str, Any]:
            """Parse a medication the patient described in text (name, strength, frequency) and create a confirmation proposal. Missing details are reported, never filled."""
            return sup._guarded(ctx, "med_chat_agent", lambda: _dump(sup.med_chat.parse(ctx, message, message_en)))

        @tool
        def med_photo_agent() -> dict[str, Any]:
            """Read the medication photo attached to this message and create confirmation proposals."""

            def run() -> Any:
                if not ctx.attachments:
                    return {"error": "no photo attached"}
                result = sup.med_photo.extract(ctx, ctx.attachments[0])
                if result is None:
                    return {"unreadable": True}
                return _dump(result)

            return sup._guarded(ctx, "med_photo_agent", run)

        @tool
        def interaction_agent(new_medication: str = "", ask_about_question: bool = False) -> dict[str, Any]:
            """Flag possible interactions for the patient's medication list. Use ask_about_question=true for 'can I take X with my medications?'. Never approves or forbids a combination.

            Args:
                new_medication: Name of a medication just added, if any.
                ask_about_question: True when the patient's message asks about combining a drug with their medications.
            """

            def run() -> Any:
                result = sup.interaction.check(
                    ctx,
                    new_names=[new_medication] if new_medication else None,
                    question=message if ask_about_question else None,
                    question_en=message_en if ask_about_question else None,
                    persist=False,
                )
                ctx.cards.append(Card(type="interaction", data=result.model_dump(mode="json")))
                ctx.add_citations([f.citation for f in result.flags])
                return result.model_dump(mode="json")

            return sup._guarded(ctx, "interaction_agent", run)

        @tool
        def booking_agent(request: str) -> dict[str, Any]:
            """Reschedule or cancel an existing appointment by creating a proposal for the user to confirm. For a new booking after symptoms, use start_care_pathway.

            Args:
                request: The patient's booking change request.
            """
            return sup._guarded(ctx, "booking_agent", lambda: _dump(sup.booking.handle_request(ctx, request, message_en)))

        @tool
        def provider_search_agent() -> dict[str, Any]:
            """List provider options for the specialty and urgency already established in this case. Fails if no triage has happened."""

            def run() -> Any:
                case = ctx.case
                if case is None or not case.specialty or case.final_level is None:
                    return {"error": "no triage result yet. Use start_care_pathway."}
                result = sup.provider_search.search(ctx, sup.rt.repo.get_profile(ctx.patient_id))
                ctx.cards.append(Card(type="options", data=result.model_dump(mode="json")))
                return result.model_dump(mode="json")

            return sup._guarded(ctx, "provider_search_agent", run)

        @tool
        def visit_summary_agent() -> dict[str, Any]:
            """Write or update the doctor-ready visit summary for the current case. Needs a booked appointment."""

            def run() -> Any:
                case = ctx.case
                if case is None or not case.appointment_id:
                    return {"error": "no booked appointment in this case"}
                summary, _ = sup.visit_summary.build(ctx)
                ctx.cards.append(Card(type="summary", data=summary.model_dump(mode="json")))
                return {"ok": True, "version": summary.version}

            return sup._guarded(ctx, "visit_summary_agent", run)

        @tool
        def start_care_pathway() -> dict[str, Any]:
            """Hand over to the care pathway when the patient reports symptoms or wants a doctor for a health problem. The pathway does the triage."""

            def run() -> Any:
                ctx.handoff_to_pathway = True
                return {"started": True}

            return sup._guarded(ctx, "start_care_pathway", run)

        return [
            profile_agent,
            med_chat_agent,
            med_photo_agent,
            interaction_agent,
            booking_agent,
            provider_search_agent,
            visit_summary_agent,
            start_care_pathway,
        ]

    def hooks(self, ctx: SessionContext) -> list[PolicyHook]:
        return [PolicyHook(self.rt, ctx, self.agent_id)]
