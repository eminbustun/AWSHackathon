"""Agent 17: `med_chat_agent`. Parses a medication from text. Records what the user says, never fills gaps.

Missing strength or frequency go to the clarifier. Unknown names are saved as `unverified` with a notice.
A proposal is created only for complete, confirmable items. The commit happens after the user confirms.
"""

from __future__ import annotations

from pydantic import Field

from common.contracts import MedChatResult, MedItem, Missing, Strict
from tools.runtime import SessionContext

from .base import BaseAgent


class ParsedMed(Strict):
    name: str = Field(max_length=120)
    strength: str | None = Field(default=None, max_length=40)
    frequency: str | None = Field(default=None, max_length=80)
    form: str | None = Field(default=None, max_length=40)


class MedParse(Strict):
    items: list[ParsedMed] = Field(default_factory=list, max_length=5)


class MedChatAgent(BaseAgent):
    agent_id = "med_chat_agent"
    tier = "light"
    temperature = 0.0

    def parse(self, ctx: SessionContext, text: str, text_en: str) -> MedChatResult:
        box = self.toolbox(ctx)
        lang = ctx.lang
        parsed = self.call_llm(ctx, MedParse, text=text, text_en=text_en)
        items: list[MedItem] = []
        missing: list[Missing] = []
        proposal_ids: list[str] = []
        notice: str | None = None

        for p in parsed.items:
            info = box.call("lookup_drug", name=p.name)
            known = info is not None
            item = MedItem(
                name=p.name,
                generic=info.generic if info else None,
                drug_class=info.primary_class if info else None,
                strength=p.strength,
                form=p.form,
                frequency=p.frequency,
                status="active" if known else "unverified",
                source="chat",
            )
            items.append(item)
            if not known:
                notice = box.call("get_safety_text", key="drug_not_recognized", lang=lang)
            gaps = [f for f, v in (("strength", p.strength), ("frequency", p.frequency)) if not v]
            for g in gaps:
                missing.append(Missing(field=f"{p.name}:{g}", why=f"{g} was not stated for {p.name}", priority=2))
            if gaps:
                continue  # never suggest a value. Wait for the user's answer, then propose.
            proposal = box.call(
                "propose_medication",
                payload={
                    "name_display": p.name,
                    "generic": item.generic,
                    "drug_class": item.drug_class,
                    "strength": p.strength,
                    "form": p.form,
                    "frequency": p.frequency,
                    "source": "chat",
                    "status": item.status,
                },
            )
            proposal_ids.append(proposal.proposal_id)
        return MedChatResult(items=items, missing=missing, proposal_ids=proposal_ids, unverified_notice=notice)

    def propose_completed(self, ctx: SessionContext, item: MedItem) -> str:
        """After the user supplied the missing detail. Returns the proposal id."""
        proposal = self.toolbox(ctx).call(
            "propose_medication",
            payload={
                "name_display": item.name or "",
                "generic": item.generic,
                "drug_class": item.drug_class,
                "strength": item.strength,
                "form": item.form,
                "frequency": item.frequency,
                "source": "chat",
                "status": item.status if item.status != "stopped" else "active",
            },
        )
        return proposal.proposal_id
