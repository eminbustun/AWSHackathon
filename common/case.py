"""Case state: the shared blackboard (AGENT_SPEC section 3.4).

Agents write only the fields they own. `Case.write` is the single enforcement point and is
what the `update_case` tool calls. `final_level` can never decrease (P2).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .contracts import (
    BookingProposalOut,
    Facts,
    InteractionFlag,
    Lang,
    Level,
    ProviderOption,
    QuickReply,
    RiskResult,
    SearchFilters,
    Strict,
    TriageResult,
)

GraphState = Literal[
    "idle", "running", "waiting_for_user", "parked", "timed_out", "done", "cancelled", "emergency"
]

PendingKind = Literal[
    "clarify",
    "choose_option",
    "widen_filters",
    "confirm_proposal",
    "medication_detail",
    "resume_after_timeout",
]


class PendingQuestion(Strict):
    """A question the user has not answered yet (the interrupt payload)."""

    kind: PendingKind
    owner: Literal["care_pathway", "supervisor"]
    field: str | None = None
    question: str = ""
    quick_replies: list[QuickReply] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class Turn(Strict):
    role: Literal["user", "assistant"]
    text: str


class Case(BaseModel):
    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    case_id: str
    patient_id: str
    lang: Lang = "en"
    utterance_en: str = ""
    original_text: str = ""  # the user's own words for the concern, kept in the original language
    facts: Facts = Field(default_factory=Facts)
    asked: list[str] = Field(default_factory=list)
    triage: TriageResult | None = None
    interactions: list[InteractionFlag] = Field(default_factory=list)
    risk: RiskResult | None = None
    final_level: Level | None = None
    specialty: str | None = None
    secondary_note: str | None = None
    filters: SearchFilters = Field(default_factory=SearchFilters)
    options: list[ProviderOption] = Field(default_factory=list)
    booking_proposal: BookingProposalOut | None = None
    appointment_id: str | None = None
    summary_id: str | None = None
    emergency_lock: bool = False
    graph_state: GraphState = "idle"

    # Runtime-owned bookkeeping
    pending: PendingQuestion | None = None
    resume_node: str | None = None
    clarifier_rounds: int = 0
    red_flag_possible: bool = False
    sentinel_emergency: bool = False
    parked_at: datetime | None = None
    disclaimer_sent: bool = False
    turns: list[Turn] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def write(self, agent_id: str, field: str, value: Any) -> None:
        """Field-scoped write. Raises `CaseWriteError` if `agent_id` does not own `field`."""
        owners = FIELD_OWNERS.get(field)
        if owners is None:
            raise CaseWriteError(f"unknown case field: {field!r}")
        if agent_id not in owners:
            raise CaseWriteError(f"{agent_id!r} may not write case field {field!r}")
        if field == "final_level" and value is not None:
            new = Level(value)
            if self.final_level is not None and new.rank < self.final_level.rank:
                raise CaseWriteError("final_level can only go up")
            value = new
        setattr(self, field, value)
        self.updated_at = datetime.now(UTC)

    def append_turn(self, role: Literal["user", "assistant"], text: str, keep: int = 8) -> None:
        self.turns.append(Turn(role=role, text=text))
        self.turns = self.turns[-keep:]

    def recent_user_texts(self, n: int = 4) -> list[str]:
        return [t.text for t in self.turns if t.role == "user"][-n:]


class CaseWriteError(PermissionError):
    pass


RUNTIME = "runtime"

# field -> agent ids allowed to write it. "runtime" is non-LLM orchestration code.
FIELD_OWNERS: dict[str, set[str]] = {
    "lang": {"language_agent"},
    "utterance_en": {"language_agent"},
    "original_text": {RUNTIME},
    "facts": {"triage_agent", "clarifier"},
    "asked": {"clarifier"},
    "triage": {"triage_agent"},
    "interactions": {"interaction_agent", RUNTIME},
    "risk": {"risk_adjuster"},
    "final_level": {"risk_adjuster"},
    "specialty": {"specialty_router"},
    "secondary_note": {"specialty_router"},
    "filters": {"provider_search_agent", RUNTIME},
    "options": {"provider_search_agent", RUNTIME},
    "booking_proposal": {"booking_agent", RUNTIME},
    "appointment_id": {RUNTIME},
    "summary_id": {RUNTIME},
    "emergency_lock": {"emergency_response", RUNTIME},
    "graph_state": {RUNTIME},
    "pending": {"clarifier", "booking_agent", RUNTIME},
    "resume_node": {RUNTIME},
    "clarifier_rounds": {"clarifier", RUNTIME},
    "red_flag_possible": {RUNTIME},
    "sentinel_emergency": {RUNTIME},
    "parked_at": {RUNTIME},
    "disclaimer_sent": {RUNTIME},
}
