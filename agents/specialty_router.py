"""Agent 11: `specialty_router`. Maps the dominant symptom to a specialty using the routing table in the guideline."""

from __future__ import annotations

from pydantic import Field

from common.contracts import SpecialtyResult, Strict
from tools.runtime import SessionContext

from .base import BaseAgent, merge_knowledge, resolve_citations

SPECIALTIES = (
    "neurology",
    "ophthalmology",
    "cardiology",
    "pulmonology",
    "orthopedics",
    "physiotherapy",
    "dermatology",
    "mental_health",
    "general",
)

_Q_ROUTING = "Which specialty does each dominant symptom route to? Include the routing table and the rule for two symptoms."


class SpecialtyLLMOutput(Strict):
    specialty: str
    reason: str = Field(max_length=400)
    secondary_note: str | None = Field(default=None, max_length=300)
    citation_ids: list[str] = Field(default_factory=list)


class SpecialtyRouter(BaseAgent):
    agent_id = "specialty_router"
    tier = "light"
    temperature = 0.0

    def run(self, ctx: SessionContext) -> SpecialtyResult:
        case = ctx.case
        assert case is not None and case.final_level is not None
        box = self.toolbox(ctx)
        ans = box.call("ask_knowledge", question=_Q_ROUTING, domain="triage", lang=case.lang)
        claims, cit_map = merge_knowledge({"rt": ans})
        out = self.call_llm(
            ctx,
            SpecialtyLLMOutput,
            utterance_en=case.utterance_en,
            facts=case.facts.model_dump(),
            final_level=case.final_level.value,
            allowed_specialties=list(SPECIALTIES),
            guideline_evidence=claims,
            evidence_available=ans.evidence == "sufficient",
        )
        citations = resolve_citations(out.citation_ids, cit_map)
        specialty = out.specialty if out.specialty in SPECIALTIES else "general"
        if ans.evidence != "sufficient" or not citations:
            specialty = "general"  # no evidence for a specific route: general practitioner first
        result = SpecialtyResult(
            specialty=specialty,
            reason=out.reason.strip(),
            secondary_note=out.secondary_note,
            citations=citations,
        )
        box.call("update_case", field="specialty", value=result.specialty)
        box.call("update_case", field="secondary_note", value=result.secondary_note)
        return result
