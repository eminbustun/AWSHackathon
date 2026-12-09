from __future__ import annotations

from datetime import timedelta

from agents.med_photo_agent import LabelItem, LabelRead
from common.case import Case
from common.llm import ImageData
from common.records import Appointment
from tools.runtime import SessionContext
from tools.storage import MemoryImageStore

from .fakes import NOW


def _ctx(**kw):
    ctx = SessionContext(patient_id="PAT-01", **kw)
    ctx.case = Case(case_id="c1", patient_id="PAT-01", lang="en")
    return ctx


def test_reminder_uses_profile_language_and_skips_cancelled(app, repo):
    _, agents = app
    appt = Appointment(patient_id="PAT-01", appointment_id="A1", provider_id="PRV-01", slot_start=NOW + timedelta(hours=1), tz="Asia/Dubai")
    repo.appointments[("PAT-01", "A1")] = appt
    out = agents.reminder.compose(_ctx(), "A1", "1h")
    assert out and "Dr. Nadia Farouk" in out.body
    assert out.title == "موعدك بعد ساعة"  # PAT-01 language is Arabic, text from the catalog
    assert 0 < len(out.mention_list) <= 5
    assert agents.reminder.compose(_ctx(), "A1", "24h").mention_list == []  # list belongs to the 1 h reminder
    appt.status = "cancelled"
    assert agents.reminder.compose(_ctx(), "A1", "1h") is None


def test_med_chat_proposes_complete_item_and_flags_unknown(app, llm, repo):
    _, agents = app
    ctx = _ctx()
    res = agents.med_chat.parse(ctx, "I take 5 mg amlodipine every morning", "I take 5 mg amlodipine every morning")
    assert res.items[0].generic == "amlodipine" and res.proposal_ids and not res.missing
    assert not repo.medications  # a proposal is not a saved medication

    from agents.med_chat_agent import MedParse, ParsedMed

    llm.overrides["med_chat_agent"] = lambda d: MedParse(items=[ParsedMed(name="zorbitrex")])
    res = agents.med_chat.parse(_ctx(), "zorbitrex", "zorbitrex")
    assert res.items[0].status == "unverified" and res.unverified_notice
    assert {m.field.split(":")[1] for m in res.missing} == {"strength", "frequency"}  # never filled
    assert res.proposal_ids == []


def test_med_photo_low_confidence_goes_to_clarifier_not_to_proposal(app, rt, llm):
    _, agents = app
    store = MemoryImageStore()
    store.objects["uploads/PAT-01/a.png"] = ImageData("png", b"x")
    rt.images = store
    llm.overrides["med_photo_agent"] = lambda d: LabelRead(
        items=[
            LabelItem(name_as_printed="Norvasc 5 mg", strength="5 mg", confidence=0.95),
            LabelItem(name_as_printed="Glucophage", confidence=0.6, unreadable_fields=["strength"]),
        ]
    )
    res = agents.med_photo.extract(_ctx(attachments=["uploads/PAT-01/a.png"]), "uploads/PAT-01/a.png")
    assert len(res.proposal_ids) == 1 and len(res.missing) == 1
    assert res.items[0].generic == "amlodipine" and res.items[0].source == "label"


def test_med_photo_ignores_other_patients_key_and_unreadable(app, rt):
    _, agents = app
    rt.images = MemoryImageStore()
    assert agents.med_photo.extract(_ctx(attachments=[]), "uploads/PAT-02/a.png") is None


def test_profile_deletion_shows_what_will_be_removed(rt):
    from tools.toolbox import ToolBox

    p = ToolBox(rt, _ctx(), "profile_agent").call("propose_data_deletion", scope="all")
    assert p.payload["will_remove"]["medications"] == 1 and p.status == "pending"


def test_summary_is_factual_and_keeps_original_words(app, repo):
    _, agents = app
    ctx = _ctx()
    ctx.case.write("runtime", "original_text", "عندي صداع وزغللة منذ يومين")
    ctx.case.write("runtime", "appointment_id", "A1")
    summary, record = agents.visit_summary.build(ctx)
    assert summary.sections.concern_in_own_words == "عندي صداع وزغللة منذ يومين"
    assert summary.sections.medications == ["amlodipine"]
    assert summary.disclaimer and record.version == 1
    again, _ = agents.visit_summary.build(ctx)
    assert again.version == 2  # versions are kept
