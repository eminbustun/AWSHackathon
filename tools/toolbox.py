"""`ToolBox`: the only way an agent reaches data or side effects (AGENT_SPEC section 7).

One `ToolBox` is created per (agent, turn). It binds `patient_id` and the case from the session, checks
the permission matrix and policy before each call, writes an audit item, and records a structured event.
Write tools only create proposals (P3). There is no method for `commit_proposal` or `schedule_reminders`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from common.case import Case
from common.contracts import Card, KnowledgeAnswer, KnowledgeRequest, Proposal
from common.llm import ImageData
from common.records import (
    Appointment,
    DrugInfo,
    Medication,
    Profile,
    Provider,
    Slot,
    SummaryRecord,
)

from .kb import Passage, in_domain
from .policy import check_tool_call
from .runtime import Runtime, SessionContext, record_audit


class ToolError(RuntimeError):
    """A tool call failed for a reason the calling agent can handle (bad input, not found)."""


class PermissionDenied(PermissionError):
    def __init__(self, tool: str, agent_id: str, reason: str):
        super().__init__(f"{agent_id} may not call {tool}: {reason}")
        self.tool, self.agent_id, self.reason = tool, agent_id, reason


# ----------------------------------------------------------------------------- proposal payloads


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MedicationPayload(_Payload):
    name_display: str = Field(min_length=1, max_length=120)
    generic: str | None = Field(default=None, max_length=80)
    drug_class: str | None = Field(default=None, max_length=40)
    strength: str | None = Field(default=None, max_length=40)
    form: str | None = Field(default=None, max_length=40)
    frequency: str | None = Field(default=None, max_length=80)
    source: Literal["photo", "chat", "form", "label"] = "chat"
    status: Literal["active", "unverified"] = "active"
    confidence: float = Field(default=1.0, ge=0, le=1)
    missing_fields: list[str] = Field(default_factory=list, max_length=6)
    source_image_key: str | None = None


PROFILE_FIELDS = (
    "name",
    "language",
    "history",
    "allergies",
    "insurance",
    "birth_year",
    "sex",
    "pregnant",
    "home_lat",
    "home_lon",
    "tz",
)
DELETION_SCOPES = ("all", "medications", "appointments", "summaries")


class ToolBox:
    def __init__(self, rt: Runtime, ctx: SessionContext, agent_id: str):
        self.rt, self.ctx, self.agent_id = rt, ctx, agent_id

    # ------------------------------------------------------------------ dispatch

    def call(self, tool: str, /, **kwargs: Any) -> Any:
        impl = getattr(self, f"_t_{tool}", None)
        decision = check_tool_call(self.rt, self.ctx, self.agent_id, tool, kwargs)
        if impl is None or not decision.allowed:
            reason = decision.reason or "unknown_tool"
            record_audit(self.rt, self.ctx, self.agent_id, tool, kwargs, "denied", reason)
            self.ctx.emit("tool_called", self.agent_id, tool, status="denied", reason=reason)
            raise PermissionDenied(tool, self.agent_id, reason)
        try:
            result = impl(**kwargs)
        except ToolError as exc:
            record_audit(self.rt, self.ctx, self.agent_id, tool, kwargs, "error", str(exc)[:120])
            self.ctx.emit("tool_called", self.agent_id, tool, status="error")
            raise
        record_audit(self.rt, self.ctx, self.agent_id, tool, kwargs, "ok")
        self.ctx.emit("tool_called", self.agent_id, tool, status="ok")
        return result

    @property
    def _pid(self) -> str:
        return self.ctx.patient_id

    # ------------------------------------------------------------------ reads

    def _t_search_kb(self, query: str, domain: str, top_k: int = 6) -> list[Passage]:
        if domain not in {"triage", "medication", "referral", "summary"}:
            raise ToolError(f"unknown domain {domain!r}")
        top_k = max(1, min(top_k, 10))
        return [p for p in self.rt.kb.retrieve(query[:500], top_k) if in_domain(p, domain)]

    def _t_ask_knowledge(
        self,
        question: str,
        domain: str,
        lang: str = "en",
        context: dict[str, Any] | None = None,
    ) -> KnowledgeAnswer:
        if self.rt.knowledge is None:
            raise ToolError("knowledge agent is not wired")
        try:
            req = KnowledgeRequest(question=question[:600], domain=domain, lang=lang, context=context or {})  # type: ignore[arg-type]
        except ValidationError as exc:
            raise ToolError(f"bad knowledge request: {exc.errors()[0]['msg']}") from exc
        answer = self.rt.knowledge.ask(self.ctx, req)
        self.ctx.add_citations(answer.citations)
        for c in answer.citations:
            self.ctx.emit("guideline_cited", self.agent_id, c.doc, heading=c.heading, citation_id=c.id)
        return answer

    def _t_get_profile(self) -> Profile:
        return self.rt.repo.get_profile(self._pid)

    def _t_get_medications(self) -> list[Medication]:
        return self.rt.repo.list_medications(self._pid)

    def _t_get_case(self) -> Case:
        assert self.ctx.case is not None
        return self.ctx.case.model_copy(deep=True)

    def _t_lookup_drug(self, name: str) -> DrugInfo | None:
        return self.rt.lexicon.lookup(name[:120])

    def _t_query_providers(self, specialty: str | None = None) -> list[Provider]:
        return self.rt.repo.query_providers(specialty)

    def _t_get_open_slots(self, provider_id: str, start: datetime, end: datetime) -> list[Slot]:
        return self.rt.repo.list_open_slots(provider_id, start, end)

    def _t_get_appointments(self) -> list[Appointment]:
        return self.rt.repo.list_appointments(self._pid)

    def _t_get_summary(self, summary_id: str | None = None) -> SummaryRecord | None:
        return self.rt.repo.get_summary(self._pid, summary_id)

    def _t_read_uploaded_image(self, s3_key: str) -> ImageData:
        if self.rt.images is None:
            raise ToolError("image store not configured")
        try:
            return self.rt.images.get(s3_key)
        except (KeyError, ValueError, OSError) as exc:
            raise ToolError("image unreadable") from exc

    def _t_detect_language(self, text: str) -> tuple[str, float]:
        return self.rt.detector.detect(text)

    def _t_get_safety_text(self, key: str, lang: str, **fmt: str) -> str:
        return self.rt.safety.get(key, lang, **fmt)

    def _t_render_pdf(self, summary: dict[str, Any]) -> str | None:
        """Optional (cut line in spec section 15). Returns None when no renderer is configured."""
        if self.rt.pdf is None:
            return None
        return self.rt.pdf.render(self._pid, summary)

    def _t_export_data(self) -> str:
        if self.rt.exporter is None:
            raise ToolError("export not configured")
        return self.rt.exporter.store(self._pid, self.rt.repo.export_bundle(self._pid))

    # ------------------------------------------------------------------ case

    def _t_update_case(self, field: str, value: Any) -> None:
        assert self.ctx.case is not None
        self.ctx.case.write(self.agent_id, field, value)

    # ------------------------------------------------------------------ proposals (write to proposals only)

    def _new_proposal(self, type_: str, payload: dict[str, Any]) -> Proposal:
        proposal = Proposal(
            proposal_id=f"prop_{uuid.uuid4().hex[:12]}",
            type=type_,  # type: ignore[arg-type]
            patient_id=self._pid,
            payload=payload,
            expires_at=self.rt.now() + timedelta(minutes=self.rt.settings.proposal_ttl_minutes),
        )
        self.rt.repo.put_proposal(proposal)
        self.ctx.created_proposals.append(proposal.proposal_id)
        self.ctx.cards.append(Card(type="proposal", data=proposal.model_dump(mode="json")))
        return proposal

    def _t_propose_medication(self, payload: dict[str, Any]) -> Proposal:
        try:
            checked = MedicationPayload.model_validate(payload)
        except ValidationError as exc:
            raise ToolError(f"bad medication payload: {exc.errors()[0]['loc']}") from exc
        return self._new_proposal("medication", checked.model_dump(mode="json", exclude_none=True))

    def _t_propose_booking(
        self,
        type: Literal["book", "reschedule", "cancel"],  # noqa: A002 - matches the spec's field name
        provider_id: str | None = None,
        slot_start: datetime | None = None,
        appointment_id: str | None = None,
        reason_text: str = "",
    ) -> Proposal:
        payload: dict[str, Any] = {"reason_text": reason_text[:500], "reminders": ["-24h", "-1h"]}
        if self.ctx.case_id:
            payload["case_id"] = self.ctx.case_id
        appt: Appointment | None = None
        if type in {"reschedule", "cancel"}:
            appt = next((a for a in self.rt.repo.list_appointments(self._pid) if a.appointment_id == appointment_id), None)
            if appt is None or appt.status != "booked":
                raise ToolError("appointment not found")
            payload["appointment_id"] = appt.appointment_id
            provider_id = provider_id or appt.provider_id
        if type in {"book", "reschedule"}:
            if not provider_id or slot_start is None:
                raise ToolError("provider_id and slot_start are required")
            provider = next((p for p in self.rt.repo.query_providers() if p.provider_id == provider_id), None)
            if provider is None:
                raise ToolError("provider not found")
            if not self.rt.repo.list_open_slots(provider_id, slot_start, slot_start):
                raise ToolError("slot is not open")
            payload.update(
                provider_id=provider_id,
                provider_name=provider.name,
                slot_start=slot_start.isoformat(),
                tz=provider.tz,
            )
        elif appt is not None:
            provider = next((p for p in self.rt.repo.query_providers() if p.provider_id == appt.provider_id), None)
            payload.update(
                provider_id=appt.provider_id,
                provider_name=provider.name if provider else "",
                slot_start=appt.slot_start.isoformat(),
                tz=appt.tz,
            )
        return self._new_proposal(type, payload)

    def _t_propose_profile_change(self, field: str, value: str) -> Proposal:
        if field not in PROFILE_FIELDS:
            raise ToolError(f"field must be one of {PROFILE_FIELDS}")
        profile = self.rt.repo.get_profile(self._pid)
        current = {"history": ", ".join(profile.conditions), "allergies": ", ".join(profile.allergies)}.get(
            field, getattr(profile, field, None)
        )
        return self._new_proposal(
            "profile_change", {"field": field, "value": str(value)[:200], "current": current}
        )

    def _t_propose_data_deletion(self, scope: str) -> Proposal:
        if scope not in DELETION_SCOPES:
            raise ToolError(f"scope must be one of {DELETION_SCOPES}")
        repo = self.rt.repo
        counts = {
            "medications": len(repo.list_medications(self._pid)),
            "appointments": len(repo.list_appointments(self._pid)),
            "summaries": len(repo.export_bundle(self._pid).get("summaries", [])),
        }
        will_remove = counts if scope == "all" else {scope: counts[scope]}
        return self._new_proposal("data_deletion", {"scope": scope, "will_remove": will_remove})
