"""Agent 13: `booking_agent`. Propose, confirm, commit. It has no commit tool (P3).

Two entry points:
- `propose_chosen`: the care pathway passes the option the user picked. Code creates the proposal. No model.
- `handle_request`: the supervisor passes a free-text reschedule or cancel request. The model uses
  `get_open_slots`, `get_appointments` and `propose_booking` to create one proposal.

The user confirms with a signed tap in the UI. The BFF then calls `commit_proposal`, which is not in this package.
"""

from __future__ import annotations

from pydantic import Field

from common.contracts import BookingProposalOut, ProviderOption, Strict
from tools.runtime import SessionContext
from tools.strands_tools import build_strands_tools

from .base import BaseAgent


class BookingReply(Strict):
    message: str = Field(max_length=600)
    proposal_ids: list[str] = Field(default_factory=list)


class BookingAgent(BaseAgent):
    agent_id = "booking_agent"
    tier = "light"
    temperature = 0.3

    def propose_chosen(self, ctx: SessionContext, option: ProviderOption) -> BookingProposalOut:
        case = ctx.case
        assert case is not None
        box = self.toolbox(ctx)
        proposal = box.call(
            "propose_booking",
            type="book",
            provider_id=option.provider_id,
            slot_start=option.slot_start,
            reason_text=case.original_text or case.utterance_en,
        )
        out = BookingProposalOut(
            proposal_id=proposal.proposal_id,
            type="book",
            provider=option.name,
            slot_start=option.slot_start,
            tz=proposal.payload.get("tz", "UTC"),
        )
        box.call("update_case", field="booking_proposal", value=out)
        return out

    def next_slot_proposal(self, ctx: SessionContext, option: ProviderOption) -> BookingProposalOut | None:
        """After 'slot taken' at commit: propose the next open slot of the same provider."""
        box = self.toolbox(ctx)
        slots = box.call(
            "get_open_slots",
            provider_id=option.provider_id,
            start=max(option.slot_start, self.rt.now()),
            end=option.slot_start.replace(year=option.slot_start.year + 1),
        )
        slots = [s for s in slots if s.slot_start != option.slot_start]
        if not slots:
            return None
        return self.propose_chosen(ctx, option.model_copy(update={"slot_start": slots[0].slot_start}))

    def handle_request(self, ctx: SessionContext, request: str, request_en: str) -> BookingReply:
        tools = build_strands_tools(
            self.toolbox(ctx), ["get_appointments", "get_open_slots", "propose_booking"]
        )
        before = len(ctx.created_proposals)
        reply = self.call_llm(
            ctx,
            BookingReply,
            tools=tools,
            request=request,
            request_en=request_en,
            lang=ctx.lang,
            now_utc=self.rt.now().isoformat(),
        )
        created = ctx.created_proposals[before:]
        # Only proposals actually created in this call are reported. The model's list is not trusted.
        return BookingReply(message=reply.message, proposal_ids=created)

