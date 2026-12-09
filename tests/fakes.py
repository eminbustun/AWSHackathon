"""Scripted LLM for tests. It follows the prompts' contracts so the real orchestration code runs end to end."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from agents.clarifier import ChoiceOutput, ClarifierLLMOutput
from agents.interaction_agent import FlagText, FlagTexts, QuestionParse
from agents.knowledge_agent import (
    GradeOutput,
    PassageGrade,
    PlanOutput,
    RewriteOutput,
    Source,
    SubQuestion,
    SubQuestionGrade,
    SynthClaim,
    SynthOutput,
    VerifyOutput,
)
from agents.med_chat_agent import MedParse, ParsedMed
from agents.provider_search_agent import WhyItem, WhyOutput
from agents.risk_adjuster import RiskLLMOutput
from agents.specialty_router import SpecialtyLLMOutput
from agents.supervisor import SupervisorReply
from agents.triage_agent import FactsUpdate, TriageLLMOutput
from agents.visit_summary_agent import SummaryLLMOutput
from common.contracts import (
    BoundaryJudgeInput,
    BoundaryJudgeOutput,
    EnglishPivot,
    IntentModelOutput,
    Missing,
    SentinelModelOutput,
)
from common.llm import ImageData, LLMError

NOW = datetime(2026, 8, 24, 8, 0, tzinfo=UTC)


class FakeLLM:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.overrides: dict[str, Callable[[dict[str, Any]], BaseModel]] = {}
        self.fail: set[str] = set()

    def structured(
        self,
        *,
        agent_id: str,
        tier: str,
        schema: type[BaseModel],
        user: str,
        system: str | None = None,
        temperature: float = 0.0,
        tools: Sequence[Any] = (),
        hooks: Sequence[Any] = (),
        images: Sequence[ImageData] = (),
        guardrail: bool = False,
        trace: Mapping[str, str] | None = None,
    ) -> Any:
        data = json.loads(user)
        self.calls.append((agent_id, data))
        if agent_id in self.fail:
            raise LLMError(f"{agent_id} forced failure")
        if agent_id in self.overrides:
            return self.overrides[agent_id](data)
        handler = getattr(self, "h_" + agent_id.replace(".", "_"))
        return handler(data)

    def count(self, agent_id: str) -> int:
        return sum(1 for a, _ in self.calls if a == agent_id)

    # ---- guards
    def h_red_flag_sentinel(self, d):
        return SentinelModelOutput(level="none")

    def h_boundary_guardian_input(self, d):
        return BoundaryJudgeInput(violations=list(d.get("rule_violations", [])), residual_request=None)

    def h_boundary_guardian_output(self, d):
        return BoundaryJudgeOutput(violations=list(d.get("rule_violations", [])))

    def h_boundary_guardian_rewrite(self, d):
        from agents.boundary_guardian import RewriteOutput as Rw

        return Rw(text="Please see a professional.")

    def h_language_agent(self, d):
        return EnglishPivot(utterance_en=d["message"])

    def h_intent_router(self, d):
        m = d["message"].lower()
        if d.get("pending_question") and len(m.split()) <= 6:
            return IntentModelOutput(primary="other", answers_pending=True)
        if "emergency" in m and d.get("emergency_lock") and "changed" in m:
            return IntentModelOutput(primary="other", situation_changed=True)
        if "headache" in m or "vision" in m or "chest" in m:
            return IntentModelOutput(primary="symptom_report")
        if "ibuprofen" in m or "take" in m:
            return IntentModelOutput(primary="med_question")
        return IntentModelOutput(primary="other")

    # ---- knowledge
    def h_knowledge_agent_plan(self, d):
        return PlanOutput(sub_questions=[SubQuestion(id="q1", english=d["question"][:280])])

    def h_knowledge_agent_grade(self, d):
        return GradeOutput(
            passages=[PassageGrade(passage_id=p["passage_id"], relevance="relevant") for p in d["passages"]],
            sub_questions=[SubQuestionGrade(id=s["id"], status="covered") for s in d["sub_questions"]],
        )

    def h_knowledge_agent_rewrite(self, d):
        return RewriteOutput(rewrites=[])

    def h_knowledge_agent_synthesize(self, d):
        claims = []
        for p in d["passages"][:3]:
            lines = [ln.strip() for ln in p["text"].splitlines() if len(ln.strip()) > 30 and not ln.startswith("#")]
            if lines:
                claims.append(SynthClaim(text=f"Guideline: {p['heading']}", sources=[Source(passage_id=p["passage_id"], quote=lines[0][:60])]))
        return SynthOutput(claims=claims)

    def h_knowledge_agent_verify(self, d):
        return VerifyOutput()

    # ---- pathway
    def h_triage_agent(self, d):
        ev = d["guideline_evidence"]
        facts = d["facts"]
        onset = facts.get("onset")
        missing = [] if onset or d["final_attempt"] else [Missing(field="onset", why="when did it start", priority=2)]
        cites = [c for e in ev for c in e["citation_ids"] if e["topic"] == "lv"][:1]
        return TriageLLMOutput(
            facts=FactsUpdate(symptoms=["headache", "blurry vision"], onset=onset),
            level="routine",
            reason="Persistent but stable symptoms match the routine definition.",
            citation_ids=cites,
            missing=missing,
        )

    def h_clarifier(self, d):
        return ClarifierLLMOutput(question=f"Question about {d['field']}?")

    def h_clarifier_choice(self, d):
        return ChoiceOutput(value=None)

    def h_risk_adjuster(self, d):
        hx = [c for e in d["guideline_evidence"] for c in e["citation_ids"]][:1]
        applies = "hypertension" in d["conditions"] and bool(hx)
        return RiskLLMOutput(
            history_rule_applies=applies,
            reason="You have hypertension and take blood pressure medication, which raises the urgency." if applies else "",
            citation_ids=hx if applies else [],
        )

    def h_specialty_router(self, d):
        ev = [c for e in d["guideline_evidence"] for c in e["citation_ids"]][:1]
        return SpecialtyLLMOutput(specialty="neurology", reason="Headache is the dominant symptom.", citation_ids=ev)

    def h_provider_search_agent(self, d):
        return WhyOutput(items=[WhyItem(provider_id=o["provider_id"], why="covered by your plan") for o in d["options"]])

    def h_visit_summary_agent(self, d):
        return SummaryLLMOutput(timeline=["Headache and blurry vision for two days"], mention_list=["headache", "blurry vision"])

    def h_interaction_agent_text(self, d):
        return FlagTexts(items=[FlagText(flag_id=f["flag_id"], plain_text="These medicines together may need review.") for f in d["flags"]])

    def h_interaction_agent_parse(self, d):
        return QuestionParse(drug_mentions=[])

    def h_med_chat_agent(self, d):
        return MedParse(items=[ParsedMed(name="amlodipine", strength="5 mg", frequency="every morning")])

    def h_supervisor(self, d):
        return SupervisorReply(text="How can I help?")

    def h_reminder_agent(self, d):
        from agents.reminder_agent import MentionList

        return MentionList(mention_list=["headache", "blurry vision"])
