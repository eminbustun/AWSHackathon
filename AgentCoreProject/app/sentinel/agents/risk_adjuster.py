"""Agent 9: `risk_adjuster`. Raises urgency from history and medications.

`final_level = min(emergency, max(sentinel, triage.level + delta))`, computed in code (P2). The delta is
+1 only with a citation from the guideline's history list, when a serious interaction was flagged, or when
the guideline's "choose the more cautious level" rule applies with a citation. It is never negative.
"""

from __future__ import annotations

from pydantic import Field

from common.contracts import Level, RiskResult, Strict, compute_final_level
from tools.runtime import SessionContext

from .base import BaseAgent, merge_knowledge, resolve_citations

_Q_HISTORY = (
    "Which existing conditions or history raise the urgency of otherwise routine symptoms, and which "
    "age considerations apply?"
)


class RiskLLMOutput(Strict):
    history_rule_applies: bool
    uncertain: bool = False
    reason: str = Field(default="", max_length=500)
    citation_ids: list[str] = Field(default_factory=list)


class RiskAdjuster(BaseAgent):
    agent_id = "risk_adjuster"
    tier = "standard"
    temperature = 0.0

    def run(self, ctx: SessionContext) -> RiskResult:
        case = ctx.case
        assert case is not None and case.triage is not None, "risk_adjuster runs after triage"
        box = self.toolbox(ctx)
        profile = box.call("get_profile")
        meds = [m for m in box.call("get_medications") if m.status != "stopped"]
        history = box.call("ask_knowledge", question=_Q_HISTORY, domain="triage", lang=case.lang)
        claims, cit_map = merge_knowledge({"hx": history})

        serious = [f for f in case.interactions if f.severity == "serious"]
        out = self.call_llm(
            ctx,
            RiskLLMOutput,
            triage={"level": case.triage.level.value, "reason": case.triage.reason},
            symptoms=case.facts.symptoms,
            conditions=profile.conditions,
            allergies=profile.allergies,
            age=profile.age(),
            sex=profile.sex,
            pregnant=profile.pregnant,
            medications=[{"name": m.name_display, "generic": m.generic, "class": m.drug_class} for m in meds],
            serious_interactions=[{"drugs": f.drugs, "text": f.plain_text} for f in serious],
            guideline_evidence=claims,
            evidence_available=history.evidence == "sufficient",
            lang=case.lang,
        )

        cited = resolve_citations(out.citation_ids, cit_map)
        grounded_history = out.history_rule_applies and bool(cited)
        grounded_uncertain = out.uncertain and bool(cited)
        delta = 1 if (grounded_history or grounded_uncertain or serious) else 0

        citations = list(cited) if (grounded_history or grounded_uncertain) else []
        reason = out.reason.strip() if (grounded_history or grounded_uncertain) else ""
        if serious:
            citations.extend(f.citation for f in serious if f.citation not in citations)
            if not reason:
                reason = serious[0].plain_text
        if delta == 0:
            reason = ""

        result = RiskResult(
            delta=delta,  # type: ignore[arg-type]
            reason=reason,
            citations=citations,
            uncertain=grounded_uncertain,
        )
        floor = Level.EMERGENCY if case.sentinel_emergency else None
        final = compute_final_level(floor, case.triage.level, result.delta)
        if case.final_level is not None and case.final_level.rank > final.rank:
            final = case.final_level  # urgency only goes up, even if the pathway restarts in the same case
        box.call("update_case", field="risk", value=result)
        box.call("update_case", field="final_level", value=final)
        return result
