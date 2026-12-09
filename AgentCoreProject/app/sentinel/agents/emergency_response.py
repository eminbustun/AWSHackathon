"""`emergency_response`: non-LLM. Shows the reviewed emergency template and locks booking.

Returns the `emergency_guidance` template for `case.lang` with the locale's emergency number from config,
and for suicidal-ideation matches the `crisis_line` template as well. Sets `case.emergency_lock`.
Offers no booking and no further triage until the user says the situation changed.
"""

from __future__ import annotations

from common.case import RUNTIME, Case
from common.contracts import Card, IntentResult, SentinelResult
from tools.runtime import Runtime, SessionContext, record_audit
from tools.toolbox import ToolBox


class EmergencyResponse:
    agent_id = "emergency_response"

    def __init__(self, rt: Runtime):
        self.rt = rt

    def respond(
        self,
        ctx: SessionContext,
        case: Case,
        *,
        crisis: bool = False,
        matched: list[str] | None = None,
    ) -> str:
        lang = case.lang
        number = self.rt.settings.emergency_number(lang)
        box = ToolBox(self.rt, ctx, self.agent_id)
        parts = [box.call("get_safety_text", key="emergency_guidance", lang=lang, emergency_number=number)]
        if crisis:
            parts.append(box.call("get_safety_text", key="crisis_line", lang=lang, emergency_number=number))
        case.write(self.agent_id, "emergency_lock", True)
        case.write(RUNTIME, "graph_state", "emergency")
        case.write(RUNTIME, "pending", None)
        case.write(RUNTIME, "sentinel_emergency", True)
        ctx.cards.append(Card(type="emergency", data={"emergency_number": number, "crisis": crisis}))
        ctx.emit("rule_applied", self.agent_id, "emergency_override", matched=matched or [])
        record_audit(self.rt, ctx, self.agent_id, "emergency_override", {"matched": matched or []}, "ok", ",".join(matched or []))
        return "\n\n".join(parts)

    def locked_reply(self, ctx: SessionContext, case: Case) -> str:
        """Reply to any message while the lock is set. Repeats the guidance first."""
        number = self.rt.settings.emergency_number(case.lang)
        box = ToolBox(self.rt, ctx, self.agent_id)
        return "\n\n".join(
            [
                box.call("get_safety_text", key="emergency_guidance", lang=case.lang, emergency_number=number),
                box.call("get_safety_text", key="emergency_locked", lang=case.lang),
            ]
        )

    @staticmethod
    def may_unlock(case: Case, sentinel: SentinelResult, intent: IntentResult) -> bool:
        """The lock lifts only when the user states the situation changed and the sentinel finds no red flag.

        The caller then starts a new case, so `final_level` never goes down inside a case (P2).
        """
        return case.emergency_lock and intent.situation_changed and sentinel.level == "none"
