"""Agent 14: `visit_summary_agent`. Doctor-ready summary: factual, no diagnosis, no treatment.

The patient's own words are quoted from `case.original_text`, never paraphrased. Medications, allergies and
history come from the data, not from the model: code fills them, the model writes only the timeline and
the questions to ask. Interaction flags carry the reviewed label "for your doctor or pharmacist to confirm".
"""

from __future__ import annotations

from pydantic import Field

from common.contracts import Strict, SummarySections, VisitSummary
from common.llm import LLMError
from common.records import SummaryRecord
from tools.runtime import SessionContext

from .base import BaseAgent, merge_knowledge

_Q_SUMMARY = "What should a doctor-ready visit summary include, and what must it avoid?"


class SummaryLLMOutput(Strict):
    timeline: list[str] = Field(default_factory=list, max_length=8)
    questions_to_ask: list[str] = Field(default_factory=list, max_length=5)
    mention_list: list[str] = Field(default_factory=list, max_length=5)


class VisitSummaryAgent(BaseAgent):
    agent_id = "visit_summary_agent"
    tier = "standard"
    temperature = 0.3

    def build(self, ctx: SessionContext, summary_lang: str | None = None) -> tuple[VisitSummary, SummaryRecord]:
        case = ctx.case
        assert case is not None
        box = self.toolbox(ctx)
        lang = summary_lang or case.lang
        profile = box.call("get_profile")
        meds = [m for m in box.call("get_medications") if m.status != "stopped"]
        appts = [a for a in box.call("get_appointments") if a.appointment_id == case.appointment_id]
        guide = box.call("ask_knowledge", question=_Q_SUMMARY, domain="summary", lang=lang)
        claims, _ = merge_knowledge({"sm": guide})

        try:
            out = self.call_llm(
                ctx,
                SummaryLLMOutput,
                lang=lang,
                concern_in_own_words=case.original_text,
                facts=case.facts.model_dump(),
                history=profile.conditions,
                medications=[m.name_display for m in meds],
                interaction_flags=[f.plain_text for f in case.interactions],
                appointment=[a.model_dump(mode="json") for a in appts],
                summary_guidance=claims,
            )
        except (LLMError, TimeoutError):
            out = SummaryLLMOutput()  # data sections are code-filled, so the summary is still usable

        flag_label = box.call("get_safety_text", key="summary_flag_label", lang=lang)
        sections = SummarySections(
            concern_in_own_words=case.original_text,  # quoted, original language
            timeline=out.timeline or self._fallback_timeline(case),
            history=profile.conditions,
            medications=[self._med_line(m) for m in meds],
            allergies=profile.allergies,
            interaction_flags=[f"{f.plain_text} ({flag_label})" for f in case.interactions],
            questions_to_ask=out.questions_to_ask,
        )
        prior = box.call("get_summary")
        version = (prior.version + 1) if prior else 1
        summary = VisitSummary(
            lang=lang,  # type: ignore[arg-type]
            version=version,
            sections=sections,
            mention_list=out.mention_list[:5],
            flag_label=flag_label,
            disclaimer=box.call("get_safety_text", key="disclaimer", lang=lang),  # appended by code, every summary
        )
        pdf_key = box.call("render_pdf", summary=summary.model_dump(mode="json")) if self.rt.pdf else None
        summary = summary.model_copy(update={"pdf_s3_key": pdf_key})
        record = SummaryRecord(
            patient_id=ctx.patient_id,
            summary_id=prior.summary_id if prior else f"sum_{case.case_id}",
            version=version,
            lang=lang,  # type: ignore[arg-type]
            content=summary.model_dump(mode="json"),
            pdf_s3_key=pdf_key,
            created_at=self.rt.now(),
        )
        self.rt.repo.put_summary(record)  # runtime write: summaries are generated documents, not user-confirmed state
        return summary, record

    @staticmethod
    def _med_line(m) -> str:  # noqa: ANN001
        parts = [m.name_display, m.strength or "", m.frequency or ""]
        return " ".join(p for p in parts if p)

    @staticmethod
    def _fallback_timeline(case) -> list[str]:  # noqa: ANN001
        f = case.facts
        lines = []
        if f.onset:
            lines.append(f"Onset: {f.onset}")
        if f.course:
            lines.append(f"Course: {f.course}")
        if f.severity:
            lines.append(f"Severity: {f.severity}")
        return lines

