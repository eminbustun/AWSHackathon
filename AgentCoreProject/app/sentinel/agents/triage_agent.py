"""Agent 7: `triage_agent`. Urgency level from symptoms and guidelines.

Input is facts, age, sex and the English utterance. History and medications are not passed: the risk
adjuster applies them, which keeps both steps checkable. It returns `missing` instead of guessing, and the
more cautious level when guideline evidence is missing (P4). The schema has no diagnosis field.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from pydantic import Field

from common.contracts import (
    Facts,
    KnowledgeAnswer,
    Level,
    Missing,
    Strict,
    TriageResult,
)
from common.records import Profile
from tools.runtime import SessionContext

from .base import BaseAgent, merge_knowledge, resolve_citations

MAX_MISSING = 3

# Static questions are cached by the knowledge agent after the first call.
_Q_RED_FLAGS = "Which symptoms are red flags that force Emergency regardless of anything else, and what does the guidance say to advise?"
_Q_AGE = "How do age extremes (very young children and older adults) affect the urgency level, and what level should be chosen when age or history is uncertain?"


class FactsUpdate(Strict):
    symptoms: list[str] = Field(default_factory=list, max_length=10)
    onset: str | None = Field(default=None, max_length=120)
    severity: str | None = Field(default=None, max_length=120)
    course: str | None = Field(default=None, max_length=160)
    red_flags_addressed: list[str] = Field(default_factory=list, max_length=8)


class TriageLLMOutput(Strict):
    facts: FactsUpdate
    level: Level
    reason: str = Field(max_length=500)
    citation_ids: list[str] = Field(default_factory=list)
    missing: list[Missing] = Field(default_factory=list, max_length=4)


def merge_facts(old: Facts, upd: FactsUpdate) -> Facts:
    symptoms = list(dict.fromkeys([*old.symptoms, *upd.symptoms]))
    flags = list(dict.fromkeys([*old.red_flags_asked, *upd.red_flags_addressed]))
    return Facts(
        symptoms=symptoms,
        onset=upd.onset or old.onset,
        severity=upd.severity or old.severity,
        course=upd.course or old.course,
        red_flags_asked=flags,
        other=dict(old.other),
    )


class TriageAgent(BaseAgent):
    agent_id = "triage_agent"
    tier = "standard"
    temperature = 0.0

    def run(self, ctx: SessionContext, profile: Profile, *, final_attempt: bool = False) -> TriageResult:
        """Triage the case. `profile` is supplied by the runtime: only age and sex are used, never history or
        medications (the risk adjuster applies those). With `final_attempt` the clarifier budget is spent: no more questions, and the
        more cautious level is chosen with the assumption stated."""
        case = ctx.case
        assert case is not None
        box = self.toolbox(ctx)
        lang = case.lang

        # Red-flag screening before anything else when the sentinel was unsure or failed.
        if case.red_flag_possible and not case.facts.red_flags_asked and not final_attempt:
            result = TriageResult(
                level=Level.URGENT,  # provisional while a question is pending
                reason="",
                missing=[Missing(field="red_flags", why="screen for red flags before triage", priority=1)],
            )
            box.call("update_case", field="triage", value=result)
            return result

        age = profile.age()
        symptoms = case.facts.symptoms or [case.utterance_en]

        answers = self._ask_guidelines(ctx, symptoms, case.facts.onset, case.facts.course, lang)
        claims, cit_map = merge_knowledge(answers)
        grounded = answers["lv"].evidence == "sufficient" and answers["rf"].evidence == "sufficient"

        out = self.call_llm(
            ctx,
            TriageLLMOutput,
            utterance_en=case.utterance_en,
            facts=case.facts.model_dump(),
            already_asked=case.asked,
            age=age,
            sex=profile.sex,
            lang=lang,
            guideline_evidence=claims,
            evidence_available=grounded,
            final_attempt=final_attempt,
        )
        facts = merge_facts(case.facts, out.facts)
        box.call("update_case", field="facts", value=facts)

        citations = resolve_citations(out.citation_ids, cit_map)
        level = out.level
        reason = out.reason.strip()

        # P4: evidence or caution. No grounding means the more cautious level and a plain statement of why.
        if not grounded or not citations:
            level = max(level, Level.URGENT, key=lambda lv: lv.rank)
            reason = box.call("get_safety_text", key="insufficient_evidence", lang=lang)
            citations = []

        missing = [m for m in out.missing if m.field not in case.asked]
        if "red_flags" not in facts.red_flags_asked and "red_flags" not in case.asked:
            if not any(m.field == "red_flags" for m in missing):
                missing.append(Missing(field="red_flags", why="red-flag questions not yet asked", priority=1))
        missing = sorted(missing, key=lambda m: m.priority)[:MAX_MISSING]

        if final_attempt:
            if missing or "red_flags" not in facts.red_flags_asked:
                level = max(level, Level.URGENT, key=lambda lv: lv.rank)
                reason = f"{reason} {box.call('get_safety_text', key='assumption_note', lang=lang)}".strip()
            missing = []

        result = TriageResult(level=level, reason=reason, citations=citations, missing=missing)
        box.call("update_case", field="triage", value=result)
        return result

    def _ask_guidelines(
        self,
        ctx: SessionContext,
        symptoms: list[str],
        onset: str | None,
        course: str | None,
        lang: str,
    ) -> dict[str, KnowledgeAnswer]:
        box = self.toolbox(ctx)
        described = "; ".join(symptoms)
        detail = ", ".join(x for x in (f"onset {onset}" if onset else "", f"course {course}" if course else "") if x)
        q_levels = (
            f"Which urgency level (emergency, urgent, routine) applies to these symptoms: {described}"
            + (f" ({detail})" if detail else "")
            + "? Include the level definitions."
        )
        jobs = {"rf": _Q_RED_FLAGS, "lv": q_levels, "ag": _Q_AGE}
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {
                tag: pool.submit(box.call, "ask_knowledge", question=q, domain="triage", lang=lang)
                for tag, q in jobs.items()
            }
            return {tag: f.result() for tag, f in futures.items()}
