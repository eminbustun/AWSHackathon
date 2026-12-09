"""Text normalisation shared by the rule engines and the drug lexicon.

`fold` makes matching tolerant of casing, Turkish diacritics (people often type without them),
Arabic diacritics and letter variants, and Arabic-Indic digits. The same function is applied to
patterns and to input, so authors can write patterns in natural spelling.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

_TR_MAP = str.maketrans(
    {"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u", "â": "a", "î": "i", "û": "u"}
)
_AR_MAP = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ى": "ي",
        "ة": "ه",
        "ـ": "",
        "٠": "0",
        "١": "1",
        "٢": "2",
        "٣": "3",
        "٤": "4",
        "٥": "5",
        "٦": "6",
        "٧": "7",
        "٨": "8",
        "٩": "9",
        "۰": "0",
        "۱": "1",
        "۲": "2",
        "۳": "3",
        "۴": "4",
        "۵": "5",
        "۶": "6",
        "۷": "7",
        "۸": "8",
        "۹": "9",
        "’": "'",
        "‘": "'",
        "`": "'",
    }
)
_ARABIC_MARKS = re.compile("[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
_WS = re.compile(r"\s+")


def fold(text: str) -> str:
    """Lowercase and fold diacritics for matching. Not for display."""
    text = unicodedata.normalize("NFKC", text)
    text = text.lower().replace("\u0307", "")  # "İ".lower() is "i" + combining dot
    text = text.translate(_TR_MAP).translate(_AR_MAP)
    text = _ARABIC_MARKS.sub("", text)
    return _WS.sub(" ", text).strip()


def is_arabic_char(ch: str) -> bool:
    return "\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f"


def script_ratio_arabic(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(is_arabic_char(c) for c in letters) / len(letters)


def render_input(**fields: Any) -> str:
    """Render untrusted values as one JSON object for the model's user message.

    Untrusted text (user messages, photo text, provider data, KB passages) is passed as quoted
    data, never concatenated into a system prompt (spec section 7).
    """
    return json.dumps(fields, ensure_ascii=False, default=json_default, indent=None)


def json_default(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    if hasattr(obj, "value"):
        return obj.value
    return str(obj)


def first_question(text: str) -> str:
    """Keep only the first question in `text` (Latin or Arabic question mark)."""
    m = re.search(r"[?؟]", text)
    return text[: m.end()].strip() if m else text.strip()


def count_questions(text: str) -> int:
    return len(re.findall(r"[?؟]", text))
