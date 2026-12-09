"""Reviewed safety text catalog. The model never improvises these texts (P7, spec section 9).

Fails closed: a missing key or language raises. There is no silent fallback to English, because an
English refusal shown to an Arabic reader is a safety failure.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .contracts import LANGS

REQUIRED_KEYS = (
    "disclaimer",
    "refusal_diagnosis",
    "refusal_dose",
    "refusal_start_stop",
    "emergency_guidance",
    "crisis_line",
    "interaction_closing",
    "coverage_note",
    "insufficient_evidence",
    "cannot_answer",
    "try_again",
    "pathway_timeout",
    "emergency_locked",
    "redflag_question",
    "label_yes",
    "label_no",
    "assumption_note",
    "no_providers",
    "confirm_in_card",
    "summary_flag_label",
    "drug_not_recognized",
    "photo_unreadable",
    "reminder_title_24h",
    "reminder_title_1h",
    "reminder_body",
    "reminder_cancelled",
)

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "safety" / "safety_text.yaml"


class MissingSafetyText(KeyError):
    pass


class SafetyCatalog:
    def __init__(self, entries: dict[str, dict[str, str]]):
        self._entries = entries
        self.validate()

    @classmethod
    def load(cls, path: Path | str = DEFAULT_PATH) -> SafetyCatalog:
        with open(path, encoding="utf-8") as fh:
            data: dict[str, Any] = yaml.safe_load(fh)
        return cls({k: dict(v) for k, v in data.items()})

    def validate(self) -> None:
        problems = []
        for key in REQUIRED_KEYS:
            for lang in LANGS:
                if not self._entries.get(key, {}).get(lang, "").strip():
                    problems.append(f"{key}.{lang}")
        if problems:
            raise MissingSafetyText("missing safety text: " + ", ".join(problems))

    def get(self, key: str, lang: str, **fmt: str) -> str:
        try:
            text = self._entries[key][lang]
        except KeyError as exc:
            raise MissingSafetyText(f"{key}.{lang}") from exc
        return text.format(**fmt) if fmt else text

    def keys(self) -> list[str]:
        return list(self._entries)
