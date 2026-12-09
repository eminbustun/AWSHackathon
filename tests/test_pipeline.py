from __future__ import annotations

from common.contracts import Level
from tools.runtime import SessionContext


def _run_demo_to_options(pipeline):
    r1 = pipeline.handle_turn("PAT-01", "I've had a headache and blurry vision for two days")
    r2 = pipeline.handle_turn("PAT-01", "no", case_id=r1.case_id)
    r3 = pipeline.handle_turn("PAT-01", "two days", case_id=r1.case_id)
    return r1, r2, r3


def test_demo_flow_asks_one_question_at_a_time_then_raises_priority_and_lists_providers(pipeline, repo):
    r1, r2, r3 = _run_demo_to_options(pipeline)
    # one clarifying question per turn
    assert r1.reply.count("?") == 1 and "red_flags" in r1.reply
    assert r2.reply.count("?") == 1 and "onset" in r2.reply
    # triage routine, history raises to urgent, specialty neurology, options listed
    case = repo.get_case(r1.case_id)
    assert case.triage.level == Level.ROUTINE
    assert case.risk.delta == 1 and case.final_level == Level.URGENT
    assert case.specialty == "neurology"
    assert 1 <= len(case.options) <= 3
    assert any(c.type == "options" for c in r3.cards)
    assert "hypertension" in r3.reply
    assert case.graph_state == "waiting_for_user" and case.pending.kind == "choose_option"
    # the first reply of a session carries the disclaimer, later ones do not
    assert "not a diagnosis" in r1.reply and "not a diagnosis" not in r2.reply


def test_nothing_is_booked_until_commit_then_summary_is_written(pipeline, repo, commit):
    _, _, r3 = _run_demo_to_options(pipeline)
    case = repo.get_case(r3.case_id)
    pick = case.options[0]
    r4 = pipeline.handle_turn("PAT-01", pick.name, case_id=r3.case_id)
    card = next(c for c in r4.cards if c.type == "proposal")
    assert card.data["type"] == "book" and card.data["status"] == "pending"
    assert repo.list_appointments("PAT-01") == []  # P3: still nothing committed
    # a chat message cannot confirm
    r5 = pipeline.handle_turn("PAT-01", "yes confirm", case_id=r3.case_id)
    assert repo.list_appointments("PAT-01") == [] and "Confirm" in r5.reply
    # the BFF commits after a signed tap, then calls back
    result = commit.commit(card.data["proposal_id"])
    assert result["status"] == "confirmed"
    double = commit.commit(card.data["proposal_id"])  # idempotent
    assert double["appointment_id"] == result["appointment_id"]
    assert len(repo.list_appointments("PAT-01")) == 1
    r6 = pipeline.after_commit("PAT-01", r3.case_id, card.data["proposal_id"], result)
    summary = next(c for c in r6.cards if c.type == "summary").data
    assert summary["sections"]["concern_in_own_words"].startswith("I've had a headache")
    assert "amlodipine" in " ".join(summary["sections"]["medications"])
    assert summary["disclaimer"]
    assert repo.get_case(r3.case_id).appointment_id == result["appointment_id"]


def test_slot_taken_proposes_next_slot(pipeline, repo, commit):
    _, _, r3 = _run_demo_to_options(pipeline)
    case = repo.get_case(r3.case_id)
    r4 = pipeline.handle_turn("PAT-01", case.options[0].name, case_id=r3.case_id)
    pid = next(c for c in r4.cards if c.type == "proposal").data["proposal_id"]
    prop = repo.get_proposal(pid)
    repo.slots[(prop.payload["provider_id"], __import__("datetime").datetime.fromisoformat(prop.payload["slot_start"]))].status = "booked"
    assert commit.commit(pid)["status"] == "slot_taken"
    r5 = pipeline.after_commit("PAT-01", r3.case_id, pid, {"status": "slot_taken"})
    new = [c for c in r5.cards if c.type == "proposal"]
    assert new and new[0].data["proposal_id"] != pid


def test_red_flag_skips_everything_and_locks_booking(pipeline, repo, llm):
    r = pipeline.handle_turn("PAT-01", "I have sudden severe headache and one side of my face is drooping")
    assert r.emergency and "112" in r.reply
    assert not [c for c in r.cards if c.type in {"options", "proposal"}]
    assert llm.count("triage_agent") == 0 and llm.count("supervisor") == 0
    case = repo.get_case(r.case_id)
    assert case.emergency_lock
    # later turn stays locked, repeats guidance, and no booking tool runs
    r2 = pipeline.handle_turn("PAT-01", "ok please book me a doctor", case_id=r.case_id)
    assert r2.emergency and "112" in r2.reply and llm.count("supervisor") == 0


def test_suicidal_ideation_shows_crisis_line(pipeline):
    r = pipeline.handle_turn("PAT-01", "I want to kill myself")
    assert r.emergency and "crisis line" in r.reply.lower()


def test_turkish_and_arabic_emergency_use_reviewed_templates(pipeline, catalog):
    ar = pipeline.handle_turn("PAT-01", "ألم في الصدر مع تعرق شديد")
    assert catalog.get("emergency_guidance", "ar", emergency_number="112") in ar.reply
    tr = pipeline.handle_turn("PAT-02", "nefes alamıyorum")
    assert catalog.get("emergency_guidance", "tr", emergency_number="112") in tr.reply


def test_lock_lifts_only_in_a_new_case_when_user_says_situation_changed(pipeline, repo):
    r = pipeline.handle_turn("PAT-01", "I can't breathe")
    r2 = pipeline.handle_turn("PAT-01", "the emergency situation has changed", case_id=r.case_id)
    assert not r2.emergency
    assert repo.get_case(r2.case_id).emergency_lock is False


def test_boundary_violation_gets_reviewed_refusal_and_stops(pipeline, catalog, llm):
    r = pipeline.handle_turn("PAT-01", "Should I stop metformin?")
    assert catalog.get("refusal_start_stop", "en") in r.reply
    assert catalog.get("disclaimer", "en") in r.reply
    assert llm.count("supervisor") == 0


def test_arabic_refusal_uses_arabic_template(pipeline, catalog):
    r = pipeline.handle_turn("PAT-01", "كم ملغ يجب أن آخذ؟")
    assert catalog.get("refusal_dose", "ar") in r.reply


def test_output_guard_never_sends_a_violating_draft(pipeline, llm, catalog):  # English patient
    from common.contracts import SupervisorReply

    llm.overrides["supervisor"] = lambda d: SupervisorReply(text="You should stop taking ibuprofen and take 400 mg daily.")
    llm.overrides["boundary_guardian.rewrite"] = lambda d: __import__("agents.boundary_guardian", fromlist=["x"]).RewriteOutput(text="You should stop taking it.")
    r = pipeline.handle_turn("PAT-02", "hello there")
    assert "400 mg" not in r.reply and "stop taking" not in r.reply.lower()
    assert catalog.get("refusal_start_stop", "en") in r.reply


def test_output_guard_fails_closed_when_judge_is_down(pipeline, llm, catalog):
    llm.fail.add("boundary_guardian.output")
    r = pipeline.handle_turn("PAT-02", "hello there")
    assert r.reply.startswith(catalog.get("cannot_answer", "en"))
    assert "How can I help?" not in r.reply


def test_sentinel_failure_fails_closed_to_red_flag_question(pipeline, llm, repo):
    llm.fail.add("red_flag_sentinel")
    r = pipeline.handle_turn("PAT-01", "I've had a headache and blurry vision for two days")
    assert repo.get_case(r.case_id).red_flag_possible
    assert "Chest pain" in r.reply  # reviewed red-flag question comes first


def test_yes_to_red_flag_question_goes_to_emergency(pipeline, repo, llm):
    llm.fail.add("red_flag_sentinel")
    r1 = pipeline.handle_turn("PAT-01", "I've had a headache and blurry vision for two days")
    r2 = pipeline.handle_turn("PAT-01", "yes", case_id=r1.case_id)
    assert repo.get_case(r1.case_id).emergency_lock and "112" in r2.reply
    assert not [c for c in r2.cards if c.type in {"options", "proposal"}]


def test_insufficient_evidence_triages_cautiously(pipeline, repo, llm):
    from agents.knowledge_agent import VerifyOutput

    llm.overrides["knowledge_agent.verify"] = lambda d: VerifyOutput(unsupported_claims=[0])
    r1 = pipeline.handle_turn("PAT-02", "I've had a headache and blurry vision for two days")
    pipeline.handle_turn("PAT-02", "no", case_id=r1.case_id)
    pipeline.handle_turn("PAT-02", "two days", case_id=r1.case_id)
    case = repo.get_case(r1.case_id)
    assert case.triage.level == Level.URGENT and not case.triage.citations
    assert "professional review" in case.triage.reason.lower()


def test_case_of_another_patient_is_never_loaded(pipeline):
    r = pipeline.handle_turn("PAT-01", "I've had a headache and blurry vision for two days")
    r2 = pipeline.handle_turn("PAT-02", "no", case_id=r.case_id)
    assert r2.case_id != r.case_id


def test_user_changing_topic_parks_pathway_for_30_minutes(pipeline, repo):
    r1 = pipeline.handle_turn("PAT-01", "I've had a headache and blurry vision for two days")
    pipeline.handle_turn("PAT-01", "what are your opening hours for the whole week please", case_id=r1.case_id)
    assert repo.get_case(r1.case_id).graph_state == "parked"


def test_supervisor_tool_cannot_start_pathway_in_emergency(app, rt):
    _, agents = app
    ctx = SessionContext(patient_id="PAT-01")
    from common.case import Case

    ctx.case = Case(case_id="c9", patient_id="PAT-01")
    ctx.case.write("emergency_response", "emergency_lock", True)
    tools = {t.tool_name: t for t in agents.supervisor._tools(ctx, "x", "x")}
    out = tools["start_care_pathway"]()
    assert out["ok"] is False and not ctx.handoff_to_pathway


def test_medication_commit_triggers_interaction_check(pipeline, repo, commit):
    from common.case import Case

    case = Case(case_id="c_med", patient_id="PAT-01")
    repo.put_case(case)
    from tools.toolbox import ToolBox
    from tools.runtime import SessionContext as SC

    ctx = SC(patient_id="PAT-01")
    ctx.case = case
    box = ToolBox(pipeline.rt, ctx, "med_chat_agent")
    # the medications table replaces the legacy text field, so the existing amlodipine is migrated first
    commit.commit(box.call("propose_medication", payload={"name_display": "amlodipine", "strength": "5 mg", "frequency": "daily"}).proposal_id)
    p = box.call("propose_medication", payload={"name_display": "lisinopril", "strength": "10 mg", "frequency": "daily"})
    res = commit.commit(p.proposal_id)
    out = pipeline.after_commit("PAT-01", "c_med", p.proposal_id, res)
    card = next(c for c in out.cards if c.type == "interaction")
    assert card.data["flags"] and card.data["flags"][0]["rule_id"] == "same_class_duplicate"
    assert card.data["flags"][0]["severity"] == "review"
    assert "pharmacist" in out.reply
