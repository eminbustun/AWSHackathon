"""Agent 18: `profile_agent`. View, edit, export and delete the person's data.

Edits and deletion are proposals that need confirmation. Deletion shows what will be removed. Export
returns a link valid for 15 minutes. All tools are patient-bound by the runtime, so it cannot read or
change another patient's data.
"""

from __future__ import annotations

from common.contracts import Card, ProfileReply
from tools.runtime import SessionContext
from tools.strands_tools import build_strands_tools

from .base import BaseAgent


class ProfileAgent(BaseAgent):
    agent_id = "profile_agent"
    tier = "light"
    temperature = 0.3

    def handle(self, ctx: SessionContext, request: str, request_en: str) -> ProfileReply:
        box = self.toolbox(ctx)
        tools = build_strands_tools(
            box,
            ["get_profile", "get_medications", "propose_profile_change", "propose_data_deletion", "export_data"],
        )
        reply = self.call_llm(ctx, ProfileReply, tools=tools, request=request, request_en=request_en, lang=ctx.lang)
        # The profile card is built from data by code, not by the model.
        profile = box.call("get_profile")
        meds = box.call("get_medications")
        ctx.cards.append(
            Card(
                type="profile",
                data={
                    "profile": profile.model_dump(mode="json"),
                    "medications": [m.model_dump(mode="json") for m in meds],
                },
            )
        )
        return reply
