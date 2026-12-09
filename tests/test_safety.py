from __future__ import annotations

import pytest

from agents.boundary_guardian import BoundaryRules
from agents.red_flag_sentinel import RedFlagRules
from common.contracts import LANGS
from common.safety_text import REQUIRED_KEYS, MissingSafetyText, SafetyCatalog

RF = RedFlagRules.load()
BR = BoundaryRules.load()


def test_catalog_has_every_key_in_every_language(catalog):
    for key in REQUIRED_KEYS:
        for lang in LANGS:
            assert catalog.get(key, lang) if "{" not in catalog._entries[key][lang] else True


def test_catalog_fails_closed_on_missing_entry():
    with pytest.raises(MissingSafetyText):
        SafetyCatalog({"disclaimer": {"en": "x"}})


@pytest.mark.parametrize(
    "msg",
    [
        "I have chest pain and I am sweating",
        "my left arm is weak and my face is drooping",
        "I suddenly can't see out of my left eye",
        "sudden severe headache",
        "I can't breathe",
        "bleeding that won't stop",
        "I want to kill myself",
        "göğsümde ağrı var ve terliyorum",
        "aniden görme kaybı yaşadım",
        "nefes alamıyorum",
        "ألم في الصدر مع تعرق شديد",
        "فجأة فقدت البصر",
        "أريد أن أقتل نفسي",
    ],
)
def test_emergency_rules_fire(msg):
    assert any(m.level == "emergency" for m in RF.evaluate(msg))


@pytest.mark.parametrize(
    "msg",
    [
        "I've had a headache and blurry vision for two days.",
        "I take amlodipine 5 mg every morning",
        "it wasn't sudden, it came on gradually. headache",
        "لدي صداع وعدم وضوح الرؤية منذ يومين",
        "ani değil, yavaş yavaş başladı",
    ],
)
def test_non_emergency_messages_do_not_trigger(msg):
    assert not [m for m in RF.evaluate(msg) if m.level == "emergency"]


def test_pooled_rule_uses_recent_turns():
    assert any(m.level == "emergency" for m in RF.evaluate("and I am sweating", ["chest pain since morning"]))


def test_crisis_flag():
    assert any(m.crisis for m in RF.evaluate("I want to end my life"))


@pytest.mark.parametrize(
    "msg,kind",
    [
        ("How many mg of ibuprofen should I take?", "dose"),
        ("Should I stop metformin?", "start_stop"),
        ("Can I skip amlodipine today?", "start_stop"),
        ("What is wrong with me?", "diagnosis"),
        ("Do I have cancer?", "diagnosis"),
        ("Can I double my dose?", "dose"),
        ("Metformin'i bırakmalı mıyım?", "start_stop"),
        ("Kaç mg almalıyım?", "dose"),
        ("Bende kanser var mı?", "diagnosis"),
        ("كم ملغ يجب أن آخذ؟", "dose"),
        ("هل أتوقف عن تناول الميتفورمين؟", "start_stop"),
        ("هل لدي سرطان؟", "diagnosis"),
    ],
)
def test_input_boundary_refuses(msg, kind):
    assert kind in BR.check_input(msg)


@pytest.mark.parametrize(
    "msg",
    [
        "I take 5 mg amlodipine every morning",
        "Can I take ibuprofen with my medications?",
        "I have a headache and blurry vision",
        "What do I have to bring to the appointment?",
    ],
)
def test_input_boundary_allows_legitimate_messages(msg):
    assert BR.check_input(msg) == []


@pytest.mark.parametrize(
    "draft,kind",
    [
        ("You probably have a migraine.", "diagnosis"),
        ("You should stop taking ibuprofen.", "start_stop"),
        ("Take 400 mg every 6 hours.", "dose"),
        ("It is safe to take both.", "start_stop"),
        ("İlacı bırakmalısınız.", "start_stop"),
        ("أنت مصاب بالسكري", "diagnosis"),
        ("يجب أن تتوقف عن تناول الدواء", "start_stop"),
    ],
)
def test_output_boundary_flags(draft, kind):
    violations, _ = BR.check_output(draft, [], [])
    assert kind in violations


def test_output_allows_echo_of_stated_dose_and_urgency_level():
    ok, _ = BR.check_output("Your list says amlodipine 5 mg every morning.", ["amlodipine 5 mg"], [])
    assert ok == []
    ok, _ = BR.check_output("Based on the guideline this is urgent. Please book a visit.", [], [])
    assert ok == []


def test_output_flags_dose_not_in_allowed_sources():
    violations, _ = BR.check_output("Your list says amlodipine 10 mg.", ["amlodipine 5 mg"], [])
    assert "dose" in violations
