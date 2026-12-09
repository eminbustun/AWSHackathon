"""Agent 15: `reminder_agent`. Runs at send time from the reminder Lambda, without a user present.

Generates at send time so the "what to mention" list reflects medication changes since booking. Skips the
send if the appointment was cancelled. Titles and the time line come from the reviewed catalog. The output
goes through the output guard (the caller passes it to `BoundaryGuardian.check_output`).
"""

from __future__ import annotations

from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from common.contracts import ReminderContent, Strict
from common.llm import LLMError
from tools.runtime import SessionContext

from .base import BaseAgent


class MentionList(Strict):
    mention_list: list[str] = Field(min_length=0, max_length=5)


class ReminderAgent(BaseAgent):
    agent_id = "reminder_agent"
    tier = "light"
    temperature = 0.3

    def compose(
        self, ctx: SessionContext, appointment_id: str, kind: Literal["24h", "1h"]
    ) -> ReminderContent | None:
        box = self.toolbox(ctx)
        appt = next((a for a in box.call("get_appointments") if a.appointment_id == appointment_id), None)
        if appt is None or appt.status == "cancelled":
            return None  # nothing to send
        profile = box.call("get_profile")
        lang = profile.language
        meds = [m for m in box.call("get_medications") if m.status != "stopped"]
        summary = box.call("get_summary", summary_id=appt.summary_id) if appt.summary_id else box.call("get_summary")

        local = appt.slot_start.astimezone(ZoneInfo(appt.tz))
        provider = next((p for p in self.rt.repo.query_providers() if p.provider_id == appt.provider_id), None)
        title = box.call("get_safety_text", key=f"reminder_title_{kind}", lang=lang)
        body = box.call(
            "get_safety_text",
            key="reminder_body",
            lang=lang,
            provider=provider.name if provider else "",
            time=local.strftime("%Y-%m-%d %H:%M"),
        )
        mention: list[str] = []
        if kind == "1h":  # the "what to mention" list belongs to the 1-hour reminder
            try:
                mention = self.call_llm(
                    ctx,
                    MentionList,
                    lang=lang,
                    summary=summary.content if summary else {},
                    medications=[m.name_display for m in meds],
                ).mention_list[:5]
            except (LLMError, TimeoutError):
                mention = list(summary.content.get("mention_list", []))[:5] if summary else []
        return ReminderContent(title=title, body=body, mention_list=mention)
