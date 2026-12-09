"""Wiring: build the runtime and the turn pipeline with all agents."""

from __future__ import annotations

from typing import Any

from common.config import Settings
from common.llm import LLM, StrandsLLM
from common.safety_text import SafetyCatalog
from tools.dynamo_repo import DynamoRepository
from tools.kb import BedrockKnowledgeBase, KnowledgeBase
from tools.language import ComprehendDetector, LanguageDetector
from tools.lexicon import DrugLexicon
from tools.repository import Repository
from tools.runtime import Runtime
from tools.storage import S3Exporter, S3ImageStore

from agents.booking_agent import BookingAgent
from agents.boundary_guardian import BoundaryGuardian
from agents.clarifier import Clarifier
from agents.emergency_response import EmergencyResponse
from agents.intent_router import IntentRouter
from agents.interaction_agent import InteractionAgent
from agents.knowledge_agent import KnowledgeAgent
from agents.language_agent import LanguageAgent
from agents.med_chat_agent import MedChatAgent
from agents.med_photo_agent import MedPhotoAgent
from agents.profile_agent import ProfileAgent
from agents.provider_search_agent import ProviderSearchAgent
from agents.red_flag_sentinel import RedFlagSentinel
from agents.reminder_agent import ReminderAgent
from agents.risk_adjuster import RiskAdjuster
from agents.specialty_router import SpecialtyRouter
from agents.supervisor import Supervisor
from agents.triage_agent import TriageAgent
from agents.visit_summary_agent import VisitSummaryAgent
from pathway.care_pathway import CarePathway

from .turn import TurnPipeline


def build_runtime(
    settings: Settings | None = None,
    *,
    llm: LLM | None = None,
    repo: Repository | None = None,
    kb: KnowledgeBase | None = None,
    detector: LanguageDetector | None = None,
    boto_session: Any | None = None,
    **extra: Any,
) -> Runtime:
    """Defaults talk to AWS. Pass fakes for local runs and tests."""
    settings = settings or Settings.from_env()
    return Runtime(
        settings=settings,
        llm=llm or StrandsLLM(settings, boto_session),
        repo=repo or DynamoRepository(settings, boto_session),
        kb=kb or BedrockKnowledgeBase(settings, boto_session),
        safety=SafetyCatalog.load(),
        lexicon=DrugLexicon.load(),
        detector=detector or ComprehendDetector(settings.region, boto_session),
        images=extra.pop("images", None) or (S3ImageStore(settings.uploads_bucket, settings.region, boto_session) if settings.uploads_bucket else None),
        exporter=extra.pop("exporter", None) or (S3Exporter(settings.uploads_bucket, settings.region, settings.export_link_ttl_s, boto_session) if settings.uploads_bucket else None),
        **extra,
    )


class Agents:
    """All agents built once per process."""

    def __init__(self, rt: Runtime):
        self.rt = rt
        self.knowledge = KnowledgeAgent(rt)
        rt.knowledge = self.knowledge
        self.sentinel = RedFlagSentinel(rt)
        self.boundary = BoundaryGuardian(rt)
        self.language = LanguageAgent(rt)
        self.intent = IntentRouter(rt)
        self.emergency = EmergencyResponse(rt)
        self.triage = TriageAgent(rt)
        self.clarifier = Clarifier(rt)
        self.risk = RiskAdjuster(rt)
        self.interaction = InteractionAgent(rt)
        self.specialty = SpecialtyRouter(rt)
        self.provider_search = ProviderSearchAgent(rt)
        self.booking = BookingAgent(rt)
        self.visit_summary = VisitSummaryAgent(rt)
        self.reminder = ReminderAgent(rt)
        self.med_photo = MedPhotoAgent(rt)
        self.med_chat = MedChatAgent(rt)
        self.profile = ProfileAgent(rt)
        self.supervisor = Supervisor(
            rt,
            profile=self.profile,
            med_photo=self.med_photo,
            med_chat=self.med_chat,
            interaction=self.interaction,
            booking=self.booking,
            provider_search=self.provider_search,
            visit_summary=self.visit_summary,
        )
        self.pathway = CarePathway(
            rt,
            triage=self.triage,
            clarifier=self.clarifier,
            risk=self.risk,
            interaction=self.interaction,
            specialty=self.specialty,
            provider_search=self.provider_search,
            booking=self.booking,
            visit_summary=self.visit_summary,
            emergency=self.emergency,
        )


def build_pipeline(rt: Runtime) -> tuple[TurnPipeline, Agents]:
    a = Agents(rt)
    pipeline = TurnPipeline(
        rt,
        sentinel=a.sentinel,
        boundary=a.boundary,
        language=a.language,
        intent=a.intent,
        emergency=a.emergency,
        supervisor=a.supervisor,
        pathway=a.pathway,
        interaction=a.interaction,
    )
    return pipeline, a
