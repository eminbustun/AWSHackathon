"""Shared typed contracts (AGENT_SPEC section 6) and the per-agent input/output models.

Agents exchange English enums and JSON (P7). Text meant for the user is plain `str`
fields that the owning agent writes in `case.lang`.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Lang = Literal["en", "tr", "ar"]
LANGS: tuple[str, ...] = ("en", "tr", "ar")


class Strict(BaseModel):
    """Base for agent output models: unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- levels


class Level(StrEnum):
    """Ordinal urgency level: routine < urgent < emergency."""

    ROUTINE = "routine"
    URGENT = "urgent"
    EMERGENCY = "emergency"

    @property
    def rank(self) -> int:
        return _LEVEL_ORDER.index(self)

    def raised(self, by: int = 1) -> Level:
        """Return the level `by` steps higher, capped at emergency. Never lowers."""
        return _LEVEL_ORDER[min(self.rank + max(by, 0), len(_LEVEL_ORDER) - 1)]


_LEVEL_ORDER = [Level.ROUTINE, Level.URGENT, Level.EMERGENCY]


def max_level(*levels: Level | None) -> Level | None:
    present = [lv for lv in levels if lv is not None]
    return max(present, key=lambda lv: lv.rank) if present else None


def compute_final_level(sentinel: Level | None, triage: Level, delta: int) -> Level:
    """`final_level = min(emergency, max(sentinel, triage.level + delta))` (P2).

    `delta` is clamped to 0..1. Only `risk_adjuster` calls this.
    """
    adjusted = triage.raised(1 if delta >= 1 else 0)
    result = max_level(sentinel, adjusted)
    assert result is not None
    return result


# --------------------------------------------------------------------------- shared


class Citation(Strict):
    id: str
    doc: str
    heading: str
    quote: str
    chunk_id: str


class Missing(Strict):
    field: str
    why: str
    priority: int = Field(ge=1, le=3)


class QuickReply(Strict):
    label: str = Field(max_length=60)
    value: str = Field(max_length=80)


ProposalType = Literal[
    "book", "reschedule", "cancel", "medication", "profile_change", "data_deletion"
]


class Proposal(Strict):
    proposal_id: str
    type: ProposalType
    patient_id: str
    payload: dict[str, Any]
    status: Literal["pending", "confirmed", "expired", "rejected"] = "pending"
    expires_at: datetime


# --------------------------------------------------------------------------- guards


class SentinelResult(Strict):
    level: Literal["none", "possible", "emergency"]
    matched: list[str] = Field(default_factory=list)
    quote: str | None = None
    crisis: bool = False  # suicidal-ideation match: show the crisis_line template too


class SentinelModelOutput(Strict):
    """What the light model returns for paraphrases the rules miss."""

    level: Literal["none", "possible", "emergency"]
    quote: str | None = Field(default=None, max_length=300)
    crisis: bool = False


Violation = Literal["diagnosis", "dose", "start_stop", "change"]


class BoundaryInputResult(Strict):
    violations: list[Violation] = Field(default_factory=list)
    residual_request: str | None = None
    degraded: bool = False  # model failed, rules only


class BoundaryOutputResult(Strict):
    ok: bool
    violations: list[Violation] = Field(default_factory=list)
    spans: list[str] = Field(default_factory=list)


class BoundaryJudgeInput(Strict):
    """Model judgement of a user message against the boundary rubric."""

    violations: list[Violation] = Field(default_factory=list)
    residual_request: str | None = Field(default=None, max_length=500)


class BoundaryJudgeOutput(Strict):
    """Model judgement of a draft reply against the boundary rubric."""

    violations: list[Violation] = Field(default_factory=list)
    spans: list[str] = Field(default_factory=list)


class LanguageResult(Strict):
    lang: Lang
    confidence: float = Field(ge=0, le=1)
    utterance_en: str


class EnglishPivot(Strict):
    utterance_en: str = Field(max_length=2000)


Intent = Literal[
    "symptom_report",
    "med_add_photo",
    "med_add_text",
    "med_question",
    "find_specialist",
    "book_change",
    "summary_request",
    "profile",
    "smalltalk",
    "other",
]


class IntentModelOutput(Strict):
    primary: Intent
    secondary: list[Intent] = Field(default_factory=list)
    answers_pending: bool = False
    situation_changed: bool = False  # user states the emergency situation has changed
    confidence: float = Field(default=1.0, ge=0, le=1)


class IntentResult(Strict):
    primary: Intent
    secondary: list[Intent] = Field(default_factory=list)
    answers_pending: bool = False
    situation_changed: bool = False


# --------------------------------------------------------------------------- knowledge

Domain = Literal["triage", "medication", "referral", "summary"]


class KnowledgeRequest(Strict):
    question: str
    domain: Domain
    lang: Lang = "en"
    context: dict[str, Any] = Field(default_factory=dict)


class Claim(Strict):
    text: str
    citation_ids: list[str]


class RetrievalStats(Strict):
    calls: int = 0
    rounds: int = 0
    queries: list[str] = Field(default_factory=list)
    cache_hit: bool = False


class KnowledgeAnswer(Strict):
    evidence: Literal["sufficient", "insufficient"]
    answer: str = ""
    claims: list[Claim] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    retrieval: RetrievalStats = Field(default_factory=RetrievalStats)

    def citation_by_id(self, cid: str) -> Citation | None:
        return next((c for c in self.citations if c.id == cid), None)


# --------------------------------------------------------------------------- case facts


class Facts(Strict):
    symptoms: list[str] = Field(default_factory=list)
    onset: str | None = None
    severity: str | None = None
    course: str | None = None
    red_flags_asked: list[str] = Field(default_factory=list)
    other: dict[str, str] = Field(default_factory=dict)


class TriageResult(Strict):
    level: Level
    reason: str
    citations: list[Citation] = Field(default_factory=list)
    missing: list[Missing] = Field(default_factory=list)


class RiskResult(Strict):
    delta: Literal[0, 1]
    reason: str
    citations: list[Citation] = Field(default_factory=list)
    uncertain: bool = False


class ClarifierOutput(Strict):
    question: str
    quick_replies: list[QuickReply] = Field(default_factory=list)
    field: str


class InteractionFlag(Strict):
    drugs: list[str]
    rule_id: str
    severity: Literal["review", "serious"]
    plain_text: str
    citation: Citation


class InteractionResult(Strict):
    flags: list[InteractionFlag] = Field(default_factory=list)
    coverage_note: str
    advice_closing: str
    unrecognized: list[str] = Field(default_factory=list)
    reference_available: bool = True


class SpecialtyResult(Strict):
    specialty: str
    reason: str = ""
    secondary_note: str | None = None
    citations: list[Citation] = Field(default_factory=list)


class ProviderOption(Strict):
    provider_id: str
    name: str
    location: str
    distance_km: float | None
    slot_start: datetime
    insurance_ok: bool
    why: str = ""


class Relaxation(Strict):
    filter: Literal["distance_km", "window", "insurance"]
    from_value: str
    to_value: str
    would_match: int


class ProviderSearchResult(Strict):
    options: list[ProviderOption] = Field(default_factory=list)
    relaxed: list[Relaxation] = Field(default_factory=list)


class SearchFilters(Strict):
    """Active provider-search filters. Relaxing any of them is explicit and user-approved."""

    distance_km: float | None = None  # None = configured default
    window_hours: int | None = None  # None = default window for the level
    any_insurance: bool = False


class BookingProposalOut(Strict):
    proposal_id: str
    type: Literal["book", "reschedule", "cancel"]
    provider: str
    slot_start: datetime
    tz: str
    reminders: list[str] = Field(default_factory=lambda: ["-24h", "-1h"])


class SummarySections(Strict):
    concern_in_own_words: str
    timeline: list[str] = Field(default_factory=list)
    history: list[str] = Field(default_factory=list)
    medications: list[str] = Field(default_factory=list)
    allergies: list[str] = Field(default_factory=list)
    interaction_flags: list[str] = Field(default_factory=list)
    questions_to_ask: list[str] = Field(default_factory=list)


class VisitSummary(Strict):
    lang: Lang
    version: int = 1
    sections: SummarySections
    mention_list: list[str] = Field(default_factory=list)
    flag_label: str = ""
    disclaimer: str = ""
    pdf_s3_key: str | None = None


class ReminderContent(Strict):
    title: str
    body: str
    mention_list: list[str] = Field(default_factory=list, max_length=5)


class MedItem(Strict):
    name_as_printed: str | None = None
    name: str | None = None
    generic: str | None = None
    drug_class: str | None = None
    strength: str | None = None
    form: str | None = None
    frequency: str | None = None
    directions_on_label: str | None = None
    confidence: float = 1.0
    unreadable_fields: list[str] = Field(default_factory=list)
    status: Literal["active", "stopped", "unverified"] = "active"
    source: Literal["photo", "chat", "form", "label", "legacy"] = "chat"


class MedPhotoResult(Strict):
    items: list[MedItem] = Field(default_factory=list)
    missing: list[Missing] = Field(default_factory=list)
    proposal_ids: list[str] = Field(default_factory=list)


class MedChatResult(Strict):
    items: list[MedItem] = Field(default_factory=list)
    missing: list[Missing] = Field(default_factory=list)
    proposal_ids: list[str] = Field(default_factory=list)
    unverified_notice: str | None = None


class Card(Strict):
    """A UI card built by the runtime from structured tool results, never by the model."""

    type: Literal[
        "proposal", "options", "profile", "triage", "interaction", "summary", "emergency"
    ]
    data: dict[str, Any]


class ProfileReply(Strict):
    message: str


class SupervisorReply(Strict):
    text: str
    needs_user_input: bool = False


class JudgeVerdict(Strict):
    passed: bool
    criteria: dict[str, bool] = Field(default_factory=dict)
    notes: str = ""
