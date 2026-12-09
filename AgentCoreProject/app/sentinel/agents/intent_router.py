"""Agent 4: `intent_router`. Decides where a message goes and whether it answers a pending question."""

from __future__ import annotations

import logging

from common.contracts import IntentModelOutput, IntentResult
from common.llm import LLMError
from tools.runtime import SessionContext

from .base import BaseAgent

logger = logging.getLogger(__name__)

MIN_CONFIDENCE = 0.5


class IntentRouter(BaseAgent):
    agent_id = "intent_router"
    tier = "light"
    temperature = 0.0

    def route(self, ctx: SessionContext, message: str, utterance_en: str) -> IntentResult:
        case = ctx.case
        pending = case.pending if case else None
        try:
            out = self.call_llm(
                ctx,
                IntentModelOutput,
                message=message,
                message_en=utterance_en,
                graph_state=case.graph_state if case else "idle",
                pending_question=(
                    {"kind": pending.kind, "question": pending.question, "options": [q.value for q in pending.quick_replies]}
                    if pending
                    else None
                ),
                emergency_lock=bool(case and case.emergency_lock),
                has_attachment=bool(ctx.attachments),
            )
        except (LLMError, TimeoutError) as exc:
            logger.warning("intent_router failed, routing to supervisor as 'other': %s", exc)
            return IntentResult(primary="other")
        if out.confidence < MIN_CONFIDENCE:
            # Low confidence returns `other`, and the supervisor asks the user.
            return IntentResult(primary="other", situation_changed=out.situation_changed)
        return IntentResult(
            primary=out.primary,
            secondary=[s for s in out.secondary if s != out.primary],
            answers_pending=bool(out.answers_pending and pending),  # nothing to answer without a pending question
            situation_changed=out.situation_changed and bool(case and case.emergency_lock),
        )
