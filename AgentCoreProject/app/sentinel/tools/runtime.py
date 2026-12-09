"""Runtime wiring shared by every agent: dependencies, per-turn session context, audit."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from common.case import Case
from common.config import Settings
from common.contracts import Card, Citation
from common.llm import LLM
from common.records import AuditEntry
from common.safety_text import SafetyCatalog
from common.text import json_default

from .kb import KnowledgeBase
from .language import LanguageDetector
from .lexicon import DrugLexicon
from .repository import Repository
from .storage import Exporter, ImageStore, PdfRenderer

if TYPE_CHECKING:
    from agents.knowledge_agent import KnowledgeAgent

logger = logging.getLogger(__name__)


@dataclass
class Runtime:
    """Long-lived dependencies. One instance per process."""

    settings: Settings
    llm: LLM
    repo: Repository
    kb: KnowledgeBase
    safety: SafetyCatalog
    lexicon: DrugLexicon
    detector: LanguageDetector
    images: ImageStore | None = None
    exporter: Exporter | None = None
    pdf: PdfRenderer | None = None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    knowledge: KnowledgeAgent | None = None  # wired by pipeline.bootstrap

    def now(self) -> datetime:
        return self.clock()


@dataclass
class Event:
    """A structured step for the "What I did and why" panel. No model reasoning text."""

    kind: str  # node_entered | tool_called | guideline_cited | rule_applied | handoff | guard
    agent: str
    name: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class SessionContext:
    """Per-turn state. `patient_id` comes from the authenticated session, never from a model (P6)."""

    patient_id: str
    case: Case | None = None
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    attachments: list[str] = field(default_factory=list)  # S3 keys of uploads sent with this turn
    cards: list[Card] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    created_proposals: list[str] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    handoff_to_pathway: bool = False  # set by the supervisor's start_care_pathway tool

    @property
    def case_id(self) -> str | None:
        return self.case.case_id if self.case else None

    @property
    def lang(self) -> str:
        return self.case.lang if self.case else "en"

    def emit(self, kind: str, agent: str, name: str, **detail: Any) -> None:
        self.events.append(Event(kind=kind, agent=agent, name=name, detail=detail))

    def add_citations(self, citations: list[Citation]) -> None:
        known = {(c.doc, c.heading, c.quote) for c in self.citations}
        for c in citations:
            if (c.doc, c.heading, c.quote) not in known:
                self.citations.append(c)
                known.add((c.doc, c.heading, c.quote))


def args_hash(args: dict[str, Any]) -> str:
    blob = json.dumps(args, sort_keys=True, default=json_default, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def record_audit(
    rt: Runtime,
    ctx: SessionContext,
    agent: str,
    tool: str,
    args: dict[str, Any] | None = None,
    status: str = "ok",
    detail: str = "",
) -> None:
    """One audit item per tool call and per handoff. Stores a hash of the arguments, never message text."""
    entry = AuditEntry(
        patient_id=ctx.patient_id,
        event_id=uuid.uuid4().hex[:12],
        ts=rt.now(),
        agent=agent,
        tool=tool,
        args_hash=args_hash(args or {}),
        status=status,
        case_id=ctx.case_id,
        trace_id=ctx.trace_id,
        detail=detail,
    )
    try:
        rt.repo.put_audit(entry)
    except Exception:  # noqa: BLE001 - an audit outage must not take the turn down, but must be visible
        logger.exception("audit write failed for %s/%s", agent, tool)
