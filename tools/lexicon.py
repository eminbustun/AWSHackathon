"""Static drug lexicon: `lookup_drug` (AGENT_SPEC 8.4). Handles brand names and Turkish and Arabic spellings.

Unknown names return None. They are never guessed or fuzzy-matched.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from common.records import DrugInfo
from common.text import fold

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "drug_lexicon.json"

# Words that follow a drug name on packaging or in speech and carry no identity.
_NOISE = re.compile(
    r"\b(tablets?|tabs?|capsules?|caps?|syrup|film[- ]coated|mg|mcg|ml|tablet|kapsul|surup|film|"
    r"hap|film kapli)\b|\d+([.,]\d+)?|[()\[\],.;:/+-]|حبوب|اقراص|قرص|شراب|كبسولات",
    re.IGNORECASE,
)


class DrugLexicon:
    def __init__(self, drugs: list[dict]):
        self._by_alias: dict[str, DrugInfo] = {}
        for d in drugs:
            names = {d["generic"], *d.get("brands", [])}
            for names_for_lang in d.get("aliases", {}).values():
                names.update(names_for_lang)
            for name in names:
                key = fold(name)
                self._by_alias[key] = DrugInfo(
                    generic=d["generic"],
                    classes=list(d["classes"]),
                    matched_name=name,
                    brands=list(d.get("brands", [])),
                )
        self._by_generic = {i.generic: i for i in self._by_alias.values()}
        # Longest alias first, so "hydrochlorothiazide" wins over a shorter overlapping alias.
        self._scan = sorted(self._by_alias, key=len, reverse=True)

    @classmethod
    def load(cls, path: Path | str = DEFAULT_PATH) -> DrugLexicon:
        with open(path, encoding="utf-8") as fh:
            return cls(json.load(fh)["drugs"])

    def lookup(self, name: str) -> DrugInfo | None:
        key = fold(_NOISE.sub(" ", fold(name)))
        info = self._by_alias.get(key)
        if info is None:
            return None
        return info.model_copy(update={"matched_name": name.strip()})

    def classes_of(self, generic: str | None) -> list[str]:
        info = self._by_generic.get(generic or "")
        return list(info.classes) if info else []

    def find_in_text(self, text: str) -> list[DrugInfo]:
        """Drugs mentioned in free text, in order of appearance, one entry per generic."""
        folded = fold(text)
        hits: list[tuple[int, DrugInfo]] = []
        taken: list[tuple[int, int]] = []
        for alias in self._scan:
            for m in self._pattern(alias).finditer(folded):
                span = (m.start(), m.end())
                if any(s < span[1] and span[0] < e for s, e in taken):
                    continue
                taken.append(span)
                hits.append((m.start(), self._by_alias[alias]))
        seen: set[str] = set()
        out: list[DrugInfo] = []
        for _, info in sorted(hits, key=lambda h: h[0]):
            if info.generic not in seen:
                seen.add(info.generic)
                out.append(info)
        return out

    @staticmethod
    def _pattern(alias: str) -> re.Pattern[str]:
        esc = re.escape(alias)
        if re.search(r"[a-z]", alias):
            # Latin: allow short Turkish suffixes ("ibuprofenle") for longer names.
            suffix = r"[a-z]{0,4}" if len(alias) >= 5 else ""
            return re.compile(rf"(?<![a-z0-9]){esc}{suffix}(?![a-z0-9])")
        return re.compile(esc)  # Arabic attaches prefixes ("الأملوديبين"), so no boundaries
