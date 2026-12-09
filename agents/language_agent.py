"""Agent 3: `language_agent`. Detects the message language, produces the English pivot, and checks that
the final reply is in `case.lang` with drug names and numbers intact.

`case.lang` is the detected language when confidence is 0.8 or higher, else the profile language. It never
translates safety text by model: that comes from the reviewed catalog.
"""

from __future__ import annotations

import logging

from common.contracts import LANGS, EnglishPivot, LanguageResult
from common.llm import LLMError
from common.text import fold
from tools.language import HeuristicDetector
from tools.runtime import SessionContext

from .base import BaseAgent

logger = logging.getLogger(__name__)

MIN_CONFIDENCE = 0.8
MIN_CHARS_FOR_REPLY_CHECK = 20


class LanguageAgent(BaseAgent):
    agent_id = "language_agent"
    tier = "light"
    temperature = 0.0

    def _detect(self, ctx: SessionContext, text: str) -> tuple[str, float]:
        try:
            return self.toolbox(ctx).call("detect_language", text=text)
        except Exception as exc:  # noqa: BLE001 - Comprehend outage: use the local detector
            logger.warning("language detection failed, using heuristic: %s", exc)
            return HeuristicDetector().detect(text)

    def detect(self, ctx: SessionContext, message: str, profile_lang: str) -> LanguageResult:
        code, conf = self._detect(ctx, message)
        lang = code if code in LANGS and conf >= MIN_CONFIDENCE else profile_lang
        if lang not in LANGS:
            lang = "en"
        if code == "en" and conf >= MIN_CONFIDENCE:
            utterance_en = message  # already English: no model call
        else:
            utterance_en = self._pivot(ctx, message)
        return LanguageResult(lang=lang, confidence=conf, utterance_en=utterance_en)  # type: ignore[arg-type]

    def _pivot(self, ctx: SessionContext, message: str) -> str:
        try:
            return self.call_llm(ctx, EnglishPivot, message=message).utterance_en
        except (LLMError, TimeoutError) as exc:
            # Rules in the guards still run on the original text. Downstream agents get the original.
            logger.warning("English pivot failed, passing original text: %s", exc)
            return message

    def check_reply(
        self,
        ctx: SessionContext,
        reply: str,
        lang: str,
        protected_tokens: list[str] | None = None,
    ) -> list[str]:
        """Output mode. Returns problems: `language_mismatch` and `missing_token:<token>`."""
        problems: list[str] = []
        letters = sum(c.isalpha() for c in reply)
        if letters >= MIN_CHARS_FOR_REPLY_CHECK:
            code, conf = self._detect(ctx, reply)
            if code in LANGS and conf >= MIN_CONFIDENCE and code != lang:
                problems.append("language_mismatch")
        folded = fold(reply)
        for token in protected_tokens or []:
            if token and fold(token) not in folded:
                problems.append(f"missing_token:{token}")
        return problems
