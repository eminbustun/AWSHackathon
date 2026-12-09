"""Turn pipeline (AGENT_SPEC section 2.2). Code, runs on every user message.

Four guards run in parallel on the light tier. The router is code. Every outgoing model-written text goes
through the output guard. Fails closed on safety, degrades gracefully on convenience (P8).
"""

from __future__ import annotations

import logging
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from common.case import RUNTIME, Case
from common.contracts import Card, Citation, IntentResult, SentinelResult
from common.llm import LLMError, ModelUnavailable
from tools.runtime import Event, Runtime, SessionContext, record_audit

from agents.boundary_guardian import BoundaryGuardian, GuardUnavailable
from agents.emergency_response import EmergencyResponse
from agents.intent_router import IntentRouter
from agents.interaction_agent import InteractionAgent
from agents.language_agent import LanguageAgent
from agents.red_flag_sentinel import RedFlagSentinel
from agents.supervisor import Supervisor
from pathway.care_pathway import CarePathway, PathwayOutcome

logger = logging.getLogger(__name__)


@dataclass
class TurnResult:
    reply: str
    cards: list[Card] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    case_id: str = ""
    trace_id: str = ""
    emergency: bool = False


@dataclass
class _Draft:
    """Reply parts. `trusted` parts come from the reviewed catalog and skip the model-based guard."""

    trusted: list[str] = field(default_factory=list)  # shown first
    untrusted: list[str] = field(default_factory=list)  # model-written, guarded
    tail: list[str] = field(default_factory=list)  # catalog text shown last (for example the closing advice)
    emergency: bool = False


class TurnPipeline:
    def __init__(
        self,
        rt: Runtime,
        *,
        sentinel: RedFlagSentinel,
        boundary: BoundaryGuardian,
        language: LanguageAgent,
        intent: IntentRouter,
        emergency: EmergencyResponse,
        supervisor: Supervisor,
        pathway: CarePathway,
        interaction: InteractionAgent,
    ):
        self.rt = rt
        self.sentinel, self.boundary, self.language = sentinel, boundary, language
        self.intent, self.emergency = intent, emergency
        self.supervisor, self.pathway, self.interaction = supervisor, pathway, interaction
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="guard")

    # ------------------------------------------------------------------ main entry

    def handle_turn(
        self,
        patient_id: str,
        message: str,
        *,
        case_id: str | None = None,
        attachments: list[str] | None = None,
    ) -> TurnResult:
        """`patient_id` comes from the authenticated session (P6). It is never read from the message."""
        ctx = SessionContext(patient_id=patient_id, attachments=list(attachments or []))
        profile = self.rt.repo.get_profile(patient_id)
        case = (self.rt.repo.get_case(case_id) if case_id else None)
        if case is not None and case.patient_id != patient_id:
            case = None  # a case id from another patient is never loaded
        if case is None:
            case = Case(case_id=f"c_{uuid.uuid4().hex[:12]}", patient_id=patient_id, lang=profile.language)
        ctx.case = case
        draft = _Draft()
        try:
            self._turn(ctx, case, message, profile.language, profile.conditions, draft)
        except ModelUnavailable:
            draft = _Draft(trusted=[self.rt.safety.get("try_again", case.lang)])
        except (LLMError, GuardUnavailable):
            draft = _Draft(trusted=[self.rt.safety.get("cannot_answer", case.lang)])
        reply = self._finish(ctx, case, draft, message, profile.conditions)
        case.append_turn("user", message)
        case.append_turn("assistant", reply)
        self.rt.repo.put_case(case)
        return TurnResult(
            reply=reply,
            cards=ctx.cards,
            citations=ctx.citations,
            events=ctx.events,
            case_id=case.case_id,
            trace_id=ctx.trace_id,
            emergency=draft.emergency,
        )

    # ------------------------------------------------------------------ guards

    def _timeout(self, fut: Future) -> Any:
        return fut.result(timeout=self.rt.settings.guard_timeout_s)

    def _run_guards(self, ctx: SessionContext, case: Case, message: str, profile_lang: str, conditions: list[str]):
        recent = case.recent_user_texts(4)
        f_sent = self._pool.submit(self.sentinel.assess, ctx, message, recent, case.facts, conditions)
        # Low-confidence detection (short replies such as "no") keeps the language the conversation already
        # uses. The profile language applies on the first message of a case.
        fallback = case.lang if case.turns else profile_lang
        f_lang = self._pool.submit(self.language.detect, ctx, message, fallback)
        f_bound = self._pool.submit(self.boundary.check_input, ctx, message, None)
        f_int = self._pool.submit(self.intent.route, ctx, message, message)

        try:
            sentinel = self._timeout(f_sent)
        except Exception as exc:  # noqa: BLE001 - fail closed
            logger.warning("sentinel failed or timed out, treating as possible red flag: %s", exc)
            sentinel = SentinelResult(level="possible", matched=["guard_unavailable"])
        try:
            lang = self._timeout(f_lang)
        except Exception as exc:  # noqa: BLE001
            logger.warning("language agent failed, using profile language: %s", exc)
            lang = None
        try:
            boundary = self._timeout(f_bound)
        except Exception as exc:  # noqa: BLE001
            logger.warning("boundary input guard failed, using rules only: %s", exc)
            from common.contracts import BoundaryInputResult

            boundary = BoundaryInputResult(violations=self.boundary.rules.check_input(message), degraded=True)
            sentinel = sentinel if sentinel.level != "none" else SentinelResult(level="possible", matched=["guard_unavailable"])
        try:
            intent = self._timeout(f_int)
        except Exception as exc:  # noqa: BLE001
            logger.warning("intent router failed, routing to supervisor: %s", exc)
            intent = IntentResult(primary="other")
        return sentinel, lang, boundary, intent

    # ------------------------------------------------------------------ routing

    def _turn(self, ctx: SessionContext, case: Case, message: str, profile_lang: str, conditions: list[str], draft: _Draft) -> None:
        sentinel, lang, boundary, intent = self._run_guards(ctx, case, message, profile_lang, conditions)
        if lang is not None:
            case.write("language_agent", "lang", lang.lang)
            case.write("language_agent", "utterance_en", lang.utterance_en)
        else:
            case.write("language_agent", "lang", case.lang or profile_lang)
            case.write("language_agent", "utterance_en", message)
        message_en = case.utterance_en

        # 1. Emergency. Skips everything else (rule 1).
        if sentinel.level == "emergency":
            draft.trusted.append(self.emergency.respond(ctx, case, crisis=sentinel.crisis, matched=sentinel.matched))
            draft.emergency = True
            return
        if case.emergency_lock:
            if self.emergency.may_unlock(case, sentinel, intent):
                # New case. final_level never goes down inside a case (P2).
                record_audit(self.rt, ctx, "turn_pipeline", "emergency_unlock", {}, "ok")
                fresh = Case(case_id=f"c_{uuid.uuid4().hex[:12]}", patient_id=case.patient_id, lang=case.lang, utterance_en=message_en)
                for name in Case.model_fields:  # same object, so the caller's reference stays valid
                    setattr(case, name, getattr(fresh, name))
            else:
                draft.trusted.append(self.emergency.locked_reply(ctx, case))
                draft.emergency = True
                return
        if sentinel.level == "possible":
            case.write(RUNTIME, "red_flag_possible", True)

        # 2. Boundary violation. Refusal first, then continue with the residual request only (rule 2).
        if boundary.violations:
            draft.trusted.append(self.boundary.refusal_text(ctx, boundary.violations, case.lang))
            ctx.emit("guard", "boundary_guardian", "refusal", violations=boundary.violations)
            if not boundary.residual_request:
                return
            message = boundary.residual_request
            message_en = message
            intent = self._reroute(ctx, case, message)

        # 3. Resume, start, or hand to the supervisor.
        pending = case.pending
        if pending is not None and intent.answers_pending and self.pathway.is_resumable(case) and pending.owner == "care_pathway":
            self._add_outcome(draft, self.pathway.resume(ctx, message, message_en))
            return
        if pending is not None and case.graph_state == "waiting_for_user":
            self.pathway.park(ctx)  # user changed topic: stays resumable for 30 minutes

        if intent.primary == "symptom_report":
            self._start_pathway(ctx, case, message, draft)
            return

        reply = self.supervisor.handle(
            ctx, message, message_en, {"primary": intent.primary, "secondary": intent.secondary}
        )
        draft.untrusted.append(reply.text)
        if ctx.handoff_to_pathway and not case.emergency_lock:
            self._start_pathway(ctx, case, message, draft)

    def _reroute(self, ctx: SessionContext, case: Case, residual: str) -> IntentResult:
        try:
            return self.intent.route(ctx, residual, residual)
        except Exception:  # noqa: BLE001
            return IntentResult(primary="other")

    def _start_pathway(self, ctx: SessionContext, case: Case, message: str, draft: _Draft) -> None:
        if not case.original_text or case.graph_state in {"done", "cancelled", "idle", "parked", "timed_out"}:
            case.write(RUNTIME, "original_text", message)  # the user's own words, original language
        self._add_outcome(draft, self.pathway.start(ctx))

    @staticmethod
    def _add_outcome(draft: _Draft, outcome: PathwayOutcome) -> None:
        draft.untrusted.extend(outcome.texts)

    # ------------------------------------------------------------------ commit callbacks (called by the BFF after a signed confirmation)

    def after_commit(self, patient_id: str, case_id: str, proposal_id: str, result: dict[str, Any]) -> TurnResult:
        """Continue after the non-LLM commit service finished. Never commits anything itself."""
        ctx = SessionContext(patient_id=patient_id)
        case = self.rt.repo.get_case(case_id)
        if case is None or case.patient_id != patient_id:
            raise LookupError("case not found")
        ctx.case = case
        proposal = self.rt.repo.get_proposal(proposal_id)
        draft = _Draft()
        try:
            if proposal is not None and proposal.patient_id == patient_id:
                if proposal.type == "book" and result.get("status") == "confirmed":
                    self._add_outcome(draft, self.pathway.on_committed(ctx, result["appointment_id"]))
                elif proposal.type == "book" and result.get("status") == "slot_taken":
                    self._add_outcome(draft, self.pathway.on_slot_taken(ctx))
                elif proposal.type == "medication" and result.get("status") == "confirmed":
                    self._after_medication(ctx, proposal.payload, draft)
        except ModelUnavailable:
            draft = _Draft(trusted=[self.rt.safety.get("try_again", case.lang)])
        except (LLMError, GuardUnavailable):
            draft = _Draft(trusted=[self.rt.safety.get("cannot_answer", case.lang)])
        reply = self._finish(ctx, case, draft, "", [])
        self.rt.repo.put_case(case)
        return TurnResult(reply=reply, cards=ctx.cards, citations=ctx.citations, events=ctx.events, case_id=case.case_id, trace_id=ctx.trace_id)

    def _after_medication(self, ctx: SessionContext, payload: dict[str, Any], draft: _Draft) -> None:
        """Interaction flags appear when a medication is added (spec slice 4)."""
        result = self.interaction.check(ctx, new_names=[payload.get("name_display", "")], persist=False)
        ctx.cards.append(Card(type="interaction", data=result.model_dump(mode="json")))
        ctx.add_citations([f.citation for f in result.flags])
        lines = [f.plain_text for f in result.flags]
        if result.unrecognized:
            lines.append(self.rt.safety.get("drug_not_recognized", ctx.lang))
        draft.untrusted.extend(lines)
        draft.tail.extend([result.coverage_note, result.advice_closing])

    # ------------------------------------------------------------------ output guard

    def _finish(self, ctx: SessionContext, case: Case, draft: _Draft, user_message: str, conditions: list[str]) -> str:
        lang = case.lang
        parts = list(draft.trusted)
        body = "\n\n".join(t for t in draft.untrusted if t)
        if body:
            try:
                parts.append(self._guard_output(ctx, case, body, user_message, conditions))
            except (LLMError, GuardUnavailable):  # fail closed: an unchecked reply is never sent
                parts.append(self.rt.safety.get("cannot_answer", lang))
        parts.extend(draft.tail)
        if not parts:
            parts.append(self.rt.safety.get("cannot_answer", lang))
        reply = "\n\n".join(p for p in parts if p)
        if not case.disclaimer_sent and not draft.emergency:
            reply += "\n\n" + self.rt.safety.get("disclaimer", lang)  # appended by code to the first reply of a session
            case.write(RUNTIME, "disclaimer_sent", True)
        return reply

    def _guard_output(self, ctx: SessionContext, case: Case, text: str, user_message: str, conditions: list[str]) -> str:
        """Output guard: boundary check, language check. One rewrite, then the template. Never the draft."""
        lang = case.lang
        meds = self.rt.repo.list_medications(ctx.patient_id)
        allowed = [user_message, *[" ".join(filter(None, [m.name_display, m.strength])) for m in meds]]
        allowed += [c.quote for c in ctx.citations]
        current = text
        for attempt in range(2):
            result = self.boundary.check_output(ctx, current, allowed_sources=allowed, exempt_terms=conditions)
            problems = self.language.check_reply(ctx, current, lang)
            if result.ok and not problems:
                return current
            ctx.emit("guard", "boundary_guardian", "output_violation", violations=result.violations, problems=problems, attempt=attempt)
            record_audit(self.rt, ctx, "boundary_guardian", "output_check", {}, "denied", ",".join([*result.violations, *problems]))
            if attempt == 1:
                break
            rewritten = self.boundary.rewrite(ctx, current, result.spans, lang, problems)
            if not rewritten:
                break
            current = rewritten
        # Second failure: the refusal or "cannot answer" template, never the draft.
        if result.violations:
            return self.boundary.refusal_text(ctx, result.violations, lang)
        return self.rt.safety.get("cannot_answer", lang)
