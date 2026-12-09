"""Agent 8: `clarifier`. "Ask before assuming": exactly one question at a time.

Picks the highest-priority missing field that has not been asked, writes one short question in the user's
language, offers quick replies, and records the pending question (the interrupt). Code enforces the
rules: one question mark, no repeated field, at most 4 quick replies. The red-flag screening question
after a sentinel `possible` comes from the reviewed catalog.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import Field

from common.case import RUNTIME, PendingKind, PendingQuestion
from common.contracts import ClarifierOutput, Facts, Missing, QuickReply, Strict
from common.text import first_question, fold
from tools.runtime import SessionContext

from .base import BaseAgent

MAX_QUICK_REPLIES = 4

_YES = {"yes", "y", "yeah", "yep", "sure", "ok", "okay", "evet", "tamam", "olur", "نعم", "ايوه", "أجل", "اجل", "بلى"}
_NO = {"no", "n", "nope", "nah", "hayir", "yok", "degil", "لا", "كلا"}


class ClarifierLLMOutput(Strict):
    question: str = Field(max_length=300)
    quick_replies: list[QuickReply] = Field(default_factory=list, max_length=6)


class ChoiceOutput(Strict):
    value: str | None = None  # one of the allowed values, or null when the answer is unclear


class Clarifier(BaseAgent):
    agent_id = "clarifier"
    tier = "light"
    temperature = 0.3  # writer

    # ------------------------------------------------------------------ ask

    def ask(
        self,
        ctx: SessionContext,
        missing: list[Missing],
        *,
        kind: PendingKind = "clarify",
        owner: str = "care_pathway",
        context: dict[str, Any] | None = None,
    ) -> ClarifierOutput | None:
        """Ask for the highest-priority field not asked yet. Returns None when nothing is left to ask."""
        case = ctx.case
        assert case is not None
        candidates = sorted((m for m in missing if m.field not in case.asked), key=lambda m: m.priority)
        if not candidates:
            return None
        target = candidates[0]
        lang = case.lang
        box = self.toolbox(ctx)

        if target.field == "red_flags" and case.red_flag_possible:
            question = box.call("get_safety_text", key="redflag_question", lang=lang)
            replies = self.yes_no(ctx)
        else:
            out = self.call_llm(
                ctx,
                ClarifierLLMOutput,
                field=target.field,
                why=target.why,
                lang=lang,
                utterance_en=case.utterance_en,
                facts=case.facts.model_dump(),
                already_asked=case.asked,
            )
            question = first_question(out.question)  # exactly one question per reply
            replies = self._clean_replies(out.quick_replies)

        result = ClarifierOutput(question=question, quick_replies=replies, field=target.field)
        self._set_pending(ctx, result, kind, owner, context)
        case.write(self.agent_id, "asked", [*case.asked, target.field])
        if kind == "clarify":
            case.write(self.agent_id, "clarifier_rounds", case.clarifier_rounds + 1)
        return result

    def ask_custom(
        self,
        ctx: SessionContext,
        *,
        kind: PendingKind,
        field: str,
        instruction: str,
        replies: list[QuickReply],
        owner: str = "care_pathway",
        context: dict[str, Any] | None = None,
    ) -> ClarifierOutput:
        """One question driven by code (widen a filter, choose an option, fill a medication detail).

        The model only words the question. Quick replies and their values are set by the caller.
        """
        case = ctx.case
        assert case is not None
        out = self.call_llm(
            ctx,
            ClarifierLLMOutput,
            field=field,
            why=instruction,
            lang=case.lang,
            utterance_en=case.utterance_en,
            facts=case.facts.model_dump(),
            already_asked=case.asked,
            options=[r.label for r in replies],
        )
        result = ClarifierOutput(question=first_question(out.question), quick_replies=replies[:MAX_QUICK_REPLIES], field=field)
        self._set_pending(ctx, result, kind, owner, context)
        return result

    def _set_pending(
        self, ctx: SessionContext, out: ClarifierOutput, kind: PendingKind, owner: str, context: dict[str, Any] | None
    ) -> None:
        assert ctx.case is not None
        pending = PendingQuestion(
            kind=kind,
            owner=owner,  # type: ignore[arg-type]
            field=out.field,
            question=out.question,
            quick_replies=out.quick_replies,
            context=context or {},
            created_at=self.rt.now(),
        )
        ctx.case.write(self.agent_id, "pending", pending)

    @staticmethod
    def _clean_replies(replies: list[QuickReply]) -> list[QuickReply]:
        seen: set[str] = set()
        out: list[QuickReply] = []
        for r in replies:
            key = fold(r.value)
            if key and key not in seen:
                seen.add(key)
                out.append(r)
        return out[:MAX_QUICK_REPLIES]

    def yes_no(self, ctx: SessionContext) -> list[QuickReply]:
        box = self.toolbox(ctx)
        lang = ctx.lang
        return [
            QuickReply(label=box.call("get_safety_text", key="label_yes", lang=lang), value="yes"),
            QuickReply(label=box.call("get_safety_text", key="label_no", lang=lang), value="no"),
        ]

    # ------------------------------------------------------------------ answer

    def record_answer(self, ctx: SessionContext, pending: PendingQuestion, answer_en: str) -> None:
        """Store the user's answer under the field that was asked. English pivot text, user's meaning kept."""
        case = ctx.case
        assert case is not None
        field = pending.field or "other"
        text = answer_en.strip()[:300]
        facts = case.facts.model_copy(deep=True)
        if field == "onset":
            facts.onset = text
        elif field == "severity":
            facts.severity = text
        elif field == "course":
            facts.course = text
        elif field == "red_flags":
            if "red_flags" not in facts.red_flags_asked:
                facts.red_flags_asked.append("red_flags")
            facts.other["red_flags"] = text
        else:
            facts.other[field] = text
        case.write(self.agent_id, "facts", Facts.model_validate(facts.model_dump()))

    # ------------------------------------------------------------------ interpret

    def interpret(self, ctx: SessionContext, pending: PendingQuestion, text: str, text_en: str) -> str | None:
        """Map a reply to one of the pending question's quick-reply values. None when unclear.

        Order: exact value or label, then ordinal ("1", "second"), then yes/no words, then the model.
        """
        values = [r.value for r in pending.quick_replies]
        if not values:
            return None
        norm = fold(text).strip(" .!?؟")
        for r in pending.quick_replies:
            if norm in {fold(r.value), fold(r.label)}:
                return r.value
        m = re.fullmatch(r"(?:option\s*)?(\d)", norm)
        if m and 1 <= int(m.group(1)) <= len(values):
            return values[int(m.group(1)) - 1]
        if set(values) == {"yes", "no"}:
            if norm in {fold(w) for w in _YES}:
                return "yes"
            if norm in {fold(w) for w in _NO}:
                return "no"
        out = self.call_llm(
            ctx,
            ChoiceOutput,
            step="choice",
            temperature=0.0,
            question=pending.question,
            allowed_values=[{"value": r.value, "label": r.label} for r in pending.quick_replies],
            reply=text,
            reply_en=text_en,
        )
        return out.value if out.value in values else None
