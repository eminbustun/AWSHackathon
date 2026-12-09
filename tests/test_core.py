from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from agents.interaction_agent import DrugRef, InteractionRules
from agents.provider_search_agent import select
from common.case import Case, CaseWriteError
from common.contracts import KnowledgeRequest, Level, compute_final_level
from common.llm import PROMPT_DIR
from tests.fakes import NOW
from tools.policy import ALLOWED, FORBIDDEN_FOR_AGENTS, check_tool_call
from tools.runtime import SessionContext
from tools.toolbox import PermissionDenied, ToolBox


# ---- levels (P2)
def test_final_level_never_lowers_and_caps():
    assert compute_final_level(None, Level.ROUTINE, 1) == Level.URGENT
    assert compute_final_level(Level.EMERGENCY, Level.ROUTINE, 0) == Level.EMERGENCY
    assert compute_final_level(None, Level.EMERGENCY, 1) == Level.EMERGENCY
    assert compute_final_level(Level.URGENT, Level.ROUTINE, 0) == Level.URGENT


def test_case_field_ownership_and_monotonic_level():
    case = Case(case_id="c1", patient_id="PAT-01")
    with pytest.raises(CaseWriteError):
        case.write("triage_agent", "final_level", Level.URGENT)
    with pytest.raises(CaseWriteError):
        case.write("booking_agent", "triage", None)
    case.write("risk_adjuster", "final_level", Level.URGENT)
    with pytest.raises(CaseWriteError):
        case.write("risk_adjuster", "final_level", Level.ROUTINE)


# ---- permissions (P3, P6)
def _ctx(rt, **kw):
    ctx = SessionContext(patient_id="PAT-01", **kw)
    ctx.case = Case(case_id="c1", patient_id="PAT-01")
    return ctx


def test_no_agent_can_commit_or_schedule(rt):
    ctx = _ctx(rt)
    for tool in FORBIDDEN_FOR_AGENTS:
        assert not check_tool_call(rt, ctx, "booking_agent", tool, {}).allowed
        assert tool not in ALLOWED


def test_agent_without_the_tool_is_denied(rt):
    ctx = _ctx(rt)
    with pytest.raises(PermissionDenied):
        ToolBox(rt, ctx, "triage_agent").call("propose_booking", type="book")
    with pytest.raises(PermissionDenied):
        ToolBox(rt, ctx, "supervisor").call("get_profile")


def test_patient_id_argument_is_rejected(rt):
    ctx = _ctx(rt)
    with pytest.raises(PermissionDenied):
        ToolBox(rt, ctx, "profile_agent").call("get_profile", patient_id="PAT-02")


def test_emergency_lock_blocks_booking_tools(rt):
    ctx = _ctx(rt)
    ctx.case.write("emergency_response", "emergency_lock", True)
    assert not check_tool_call(rt, ctx, "booking_agent", "propose_booking", {}).allowed
    assert not check_tool_call(rt, ctx, "supervisor", "start_care_pathway", {}).allowed
    assert not check_tool_call(rt, ctx, "supervisor", "booking_agent", {}).allowed


def test_image_key_must_belong_to_patient_and_turn(rt):
    ctx = _ctx(rt, attachments=["uploads/PAT-01/a.png"])
    assert check_tool_call(rt, ctx, "med_photo_agent", "read_uploaded_image", {"s3_key": "uploads/PAT-01/a.png"}).allowed
    assert not check_tool_call(rt, ctx, "med_photo_agent", "read_uploaded_image", {"s3_key": "uploads/PAT-02/a.png"}).allowed
    assert not check_tool_call(rt, ctx, "med_photo_agent", "read_uploaded_image", {"s3_key": "uploads/PAT-01/b.png"}).allowed


def test_proposal_expires_in_15_minutes_and_is_not_committed(rt, repo):
    ctx = _ctx(rt)
    p = ToolBox(rt, ctx, "med_chat_agent").call("propose_medication", payload={"name_display": "amlodipine", "strength": "5 mg"})
    assert p.status == "pending" and p.expires_at == NOW + timedelta(minutes=15)
    assert not any(m.source == "chat" for m in repo.list_medications("PAT-01"))


# ---- prompts
def test_every_prompt_exists():
    needed = [
        "red_flag_sentinel", "boundary_guardian.input", "boundary_guardian.output", "boundary_guardian.rewrite",
        "language_agent", "intent_router", "knowledge_agent.plan", "knowledge_agent.grade",
        "knowledge_agent.rewrite", "knowledge_agent.synthesize", "knowledge_agent.verify", "triage_agent",
        "clarifier", "clarifier.choice", "risk_adjuster", "interaction_agent.text", "interaction_agent.parse",
        "specialty_router", "provider_search_agent", "booking_agent", "visit_summary_agent", "reminder_agent",
        "med_photo_agent", "med_chat_agent", "profile_agent", "supervisor", "eval_judge",
    ]
    for n in needed:
        assert (Path(PROMPT_DIR) / f"{n}.md").read_text().strip(), n


# ---- provider search equals the reference
def test_provider_search_matches_reference(rt, app):
    _, agents = app
    ctx = _ctx(rt)
    ctx.case.write("risk_adjuster", "final_level", Level.URGENT)
    ctx.case.write("specialty_router", "specialty", "neurology")
    profile = rt.repo.get_profile("PAT-01")
    result = agents.provider_search.search(ctx, profile)
    providers = rt.repo.query_providers("neurology")
    start = NOW + timedelta(minutes=60)
    slots = {p.provider_id: rt.repo.list_open_slots(p.provider_id, start, NOW + timedelta(hours=48)) for p in providers}
    ref = select(providers, slots, profile, distance_km=15, insurance_filter=True)
    assert [o.provider_id for o in result.options] == [c.provider.provider_id for c in ref][:3]
    assert result.options[0].slot_start == ref[0].slot.slot_start


def test_provider_search_never_relaxes_silently(rt, app):
    _, agents = app
    ctx = _ctx(rt)
    ctx.case.write("risk_adjuster", "final_level", Level.URGENT)
    ctx.case.write("specialty_router", "specialty", "cardiology")  # 30 km away, PlanA covered
    result = agents.provider_search.search(ctx, rt.repo.get_profile("PAT-01"))
    assert result.options == []
    assert result.relaxed and result.relaxed[0].filter == "distance_km"


# ---- interactions: classes are the join key
def test_interaction_rules_match_by_class():
    rules = InteractionRules.load()
    d = lambda n, g, *c: DrugRef(n, g, tuple(c))  # noqa: E731
    ids = lambda drugs, ctx="": {h.rule_id for h in rules.match(drugs, ctx)}  # noqa: E731
    assert "blood_thinner_with_nsaid" in ids([d("warfarin", "warfarin", "blood_thinner"), d("Advil", "ibuprofen", "nsaid")])
    assert "blood_thinner_with_nsaid" not in ids([d("warfarin", "warfarin", "blood_thinner")])
    assert "multiple_sedating" in ids([d("a", "diazepam", "sedating"), d("b", "tramadol", "sedating")])
    assert "metformin_with_contrast_dye" not in ids([d("m", "metformin", "metformin")])
    assert "metformin_with_contrast_dye" in ids([d("m", "metformin", "metformin")], "I have a CT scan with contrast")
    assert "same_class_duplicate" in ids([d("a", "amlodipine", "blood_pressure"), d("b", "lisinopril", "blood_pressure")])


# ---- knowledge agent
def test_knowledge_agent_grounds_claims_and_caches(rt, app, llm):
    _, agents = app
    ctx = _ctx(rt)
    req = KnowledgeRequest(question="Which symptoms are red flags that force Emergency?", domain="triage")
    a = agents.knowledge.ask(ctx, req)
    assert a.evidence == "sufficient" and a.citations
    assert all(c.quote and c.doc == "triage-guidelines.md" for c in a.citations)
    plans = llm.count("knowledge_agent.plan")
    b = agents.knowledge.ask(ctx, req)
    assert b.retrieval.cache_hit and llm.count("knowledge_agent.plan") == plans


def test_knowledge_agent_rejects_quote_not_in_passage(rt, app, llm):
    from agents.knowledge_agent import Source, SynthClaim, SynthOutput

    _, agents = app
    llm.overrides["knowledge_agent.synthesize"] = lambda d: SynthOutput(
        claims=[SynthClaim(text="Aspirin cures headaches.", sources=[Source(passage_id="p1", quote="aspirin cures every headache quickly")])]
    )
    a = agents.knowledge.ask(_ctx(rt), KnowledgeRequest(question="headache urgency", domain="triage"))
    assert a.evidence == "insufficient" and not a.claims


def test_knowledge_agent_insufficient_when_model_says_unsupported(rt, app, llm):
    from agents.knowledge_agent import VerifyOutput

    _, agents = app
    llm.overrides["knowledge_agent.verify"] = lambda d: VerifyOutput(unsupported_claims=[0])
    a = agents.knowledge.ask(_ctx(rt), KnowledgeRequest(question="red flags", domain="triage"))
    assert a.evidence == "insufficient"


def test_knowledge_domain_filters_documents(rt, app):
    _, agents = app
    a = agents.knowledge.ask(_ctx(rt), KnowledgeRequest(question="blood thinners with ibuprofen", domain="medication"))
    assert a.evidence == "sufficient"
    assert {c.doc for c in a.citations} == {"medication-and-referral.md"}
