"""`detect_language` tool (AGENT_SPEC 5.2 #3): Comprehend `DetectDominantLanguage` plus a local fallback."""

from __future__ import annotations

import re
from typing import Any, Protocol

from common.text import fold, script_ratio_arabic


class LanguageDetector(Protocol):
    def detect(self, text: str) -> tuple[str, float]:
        """Return (ISO 639-1 code, confidence 0..1). The code may be outside en/tr/ar."""
        ...


class ComprehendDetector:
    def __init__(self, region: str, boto_session: Any | None = None):
        import boto3

        session = boto_session or boto3.Session(region_name=region)
        self._client = session.client("comprehend", region_name=region)

    def detect(self, text: str) -> tuple[str, float]:
        # Comprehend limits input to 100 KB. Messages are far shorter, but clip anyway.
        resp = self._client.detect_dominant_language(Text=text[:5000])
        langs = resp.get("Languages", [])
        if not langs:
            return "und", 0.0
        top = max(langs, key=lambda x: x["Score"])
        return top["LanguageCode"].split("-")[0], float(top["Score"])


_TR_CHARS = re.compile(r"[çğıöşüİÇĞÖŞÜ]")
_TR_WORDS = frozenset(
    "ve bir bu icin ben var yok degil cok evet hayir mi mu ama gibi daha sonra beri gundur gunden "
    "agri basim basimda gozum ates nefes kac ilac ilacim doktor randevu merhaba selam".split()
)
_EN_WORDS = frozenset(
    "the and i have has is are my me a to of for with since days day pain headache take taking hello "
    "yes no it not what can should vision blurry".split()
)


class HeuristicDetector:
    """Script and word-list detector for local runs and as a fallback when Comprehend is unreachable."""

    def detect(self, text: str) -> tuple[str, float]:
        letters = [c for c in text if c.isalpha()]
        if len(letters) < 2:
            return "und", 0.0
        if script_ratio_arabic(text) >= 0.5:
            return "ar", 0.95
        words = re.findall(r"[a-z]+", fold(text))
        tr_hits = sum(w in _TR_WORDS for w in words)
        en_hits = sum(w in _EN_WORDS for w in words)
        if _TR_CHARS.search(text) or tr_hits > en_hits:
            return "tr", 0.9 if (_TR_CHARS.search(text) or tr_hits >= 2) else 0.7
        if en_hits:
            return "en", 0.9 if en_hits >= 2 else 0.75
        return "en", 0.5
