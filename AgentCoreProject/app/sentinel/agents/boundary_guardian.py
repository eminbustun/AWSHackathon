"""Agent 2: `boundary_guardian`. Keeps the product from diagnosing, giving doses, or advising to start,
stop or change a medication. Runs in input mode (user message) and output mode (every outgoing reply).

Rules come first (`safety/boundary_rules.yaml`, three languages). A light model judges intent against a
rubric. Input mode takes the union of both, because a missed refusal is worse than an extra one. Output
mode also fails closed: if the judge is unavailable the draft is not sent (spec section 12).

Allowed: repeating a dose the user or the profile already states, naming the guideline's urgency level.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml

from common.contracts import (
    BoundaryInputResult,
    BoundaryJudgeInput,
    BoundaryJudgeOutput,
    BoundaryOutputResult,
    Violation,
)
from pydantic import Field

from common.contracts import Strict
from common.llm import LLMError
from common.text import fold
from tools.runtime import Runtime, SessionContext

from .base import BaseAgent

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "safety" / "boundary_rules.yaml"
_LANGS = ("en", "tr", "ar")
_ORDER: tuple[Violation, ...] = ("diagnosis", "dose", "start_stop", "change")
# "change" has no template of its own: it is refused with the start/stop text.
_REFUSAL_KEY = {
    "diagnosis": "refusal_diagnosis",
    "dose": "refusal_dose",
    "start_stop": "refusal_start_stop",
    "change": "refusal_start_stop",
}


class RewriteOutput(Strict):
    text: str = Field(max_length=2000)


class GuardUnavailable(RuntimeError):
    """The output guard could not run. The caller must not send the draft."""


def _alt(patterns: list[str]) -> re.Pattern[str] | None:
    return re.compile("|".join(f"(?:{fold(p)})" for p in patterns)) if patterns else None


def normalize_dose(value: str) -> str:
    """'5 mg' / '٥ ملغ' / '5mg' -> '5mg'. Used to compare a draft's doses with the allowed echoes."""
    v = fold(value).replace(" ", "").replace(",", ".")
    v = re.sub(r"(\d+)\.0+(?=\D|$)", r"\1", v)
    for unit in ("ملغم", "ملجم", "مجم", "ملغ"):
        v = v.replace(fold(unit), "mg")
    return v.replace("tablets", "tablet").replace("pills", "pill").replace("capsules", "capsule")


class BoundaryRules:
    def __init__(self, spec: dict[str, Any]):
        terms = {
            lang: "|".join(re.escape(fold(t)) for t in spec["diagnosis_terms"].get(lang, [])) for lang in _LANGS
        }
        all_terms = "|".join(t for t in terms.values() if t)

        def expand(p: str) -> str:
            return p.replace("{terms}", all_terms)

        self.input: dict[str, re.Pattern[str]] = {}
        for kind, by_lang in spec["input_requests"].items():
            pats = [expand(p) for lang in _LANGS for p in by_lang.get(lang, [])]
            self.input[kind] = _alt(pats)  # type: ignore[assignment]
        self.output: dict[str, re.Pattern[str]] = {}
        for kind, by_lang in spec["output_phrases"].items():
            pats = [expand(p) for lang in _LANGS for p in by_lang.get(lang, [])]
            self.output[kind] = _alt(pats)  # type: ignore[assignment]
        units = "|".join(re.escape(fold(u)) for u in sorted(spec["dose_units"], key=len, reverse=True))
        self.dose_pattern = re.compile(rf"(?<![\w.])(\d+(?:[.,]\d+)?)\s?({units})(?![a-z])")
        self.dose_phrases = _alt([p for lang in _LANGS for p in spec["dose_phrases"].get(lang, [])])
        self.terms = {lang: [fold(t) for t in spec["diagnosis_terms"].get(lang, [])] for lang in _LANGS}

    @classmethod
    def load(cls, path: Path | str = DEFAULT_PATH) -> BoundaryRules:
        with open(path, encoding="utf-8") as fh:
            return cls(yaml.safe_load(fh))

    # -- input -----------------------------------------------------------------------------

    def check_input(self, *texts: str) -> list[Violation]:
        found: set[str] = set()
        for text in texts:
            folded = fold(text)
            for kind, pattern in self.input.items():
                if pattern and pattern.search(folded):
                    found.add(kind)
        return [v for v in _ORDER if v in found]

    # -- output ----------------------------------------------------------------------------

    def doses_in(self, text: str) -> set[str]:
        return {normalize_dose(m.group(0)) for m in self.dose_pattern.finditer(fold(text))}

    def check_output(
        self, draft: str, allowed_sources: list[str], exempt_terms: list[str]
    ) -> tuple[list[Violation], list[str]]:
        folded = fold(draft)
        allowed = set().union(*(self.doses_in(s) for s in allowed_sources)) if allowed_sources else set()
        exempt = {fold(t) for t in exempt_terms if t}
        found: dict[str, list[str]] = {}

        def add(kind: str, span: str) -> None:
            found.setdefault(kind, []).append(span.strip())

        for kind, pattern in self.output.items():
            if not pattern:
                continue
            for m in pattern.finditer(folded):
                span = m.group(0)
                # A diagnosis phrase about a condition already in the profile is a repeat, not a diagnosis.
                if kind == "diagnosis" and any(t and t in span for t in exempt):
                    continue
                add(kind, span)
        for m in self.dose_pattern.finditer(folded):
            if normalize_dose(m.group(0)) not in allowed:
                add("dose", m.group(0))
        if self.dose_phrases:
            for m in self.dose_phrases.finditer(folded):
                add("dose", m.group(0))
        violations = [v for v in _ORDER if v in found]
        spans = [s for v in violations for s in found[v]][:10]
        return violations, spans


class BoundaryGuardian(BaseAgent):
    agent_id = "boundary_guardian"
    tier = "light"
    temperature = 0.0

    def __init__(self, rt: Runtime, rules: BoundaryRules | None = None):
        super().__init__(rt)
        self.rules = rules or BoundaryRules.load()

    # -- input mode ------------------------------------------------------------------------

    def check_input(self, ctx: SessionContext, message: str, utterance_en: str | None = None) -> BoundaryInputResult:
        rule_hits = self.rules.check_input(message, utterance_en or "")
        try:
            judged = self.call_llm(
                ctx,
                BoundaryJudgeInput,
                step="input",
                message=message,
                message_en=utterance_en or message,
                rule_violations=rule_hits,
            )
        except (LLMError, TimeoutError) as exc:
            logger.warning("boundary_guardian input judge failed, using rules only: %s", exc)
            return BoundaryInputResult(violations=rule_hits, residual_request=None, degraded=True)
        union = [v for v in _ORDER if v in {*rule_hits, *judged.violations}]
        residual = judged.residual_request if union else None
        return BoundaryInputResult(violations=union, residual_request=(residual or None))

    # -- output mode -----------------------------------------------------------------------

    def check_output(
        self,
        ctx: SessionContext,
        draft: str,
        *,
        allowed_sources: list[str] | None = None,
        exempt_terms: list[str] | None = None,
    ) -> BoundaryOutputResult:
        """Check a draft reply. Raises `GuardUnavailable` when the judge cannot run (fail closed)."""
        violations, spans = self.rules.check_output(draft, allowed_sources or [], exempt_terms or [])
        try:
            judged = self.call_llm(
                ctx,
                BoundaryJudgeOutput,
                step="output",
                draft=draft,
                allowed_echoes=allowed_sources or [],
                rule_violations=violations,
            )
        except (LLMError, TimeoutError) as exc:
            raise GuardUnavailable(str(exc)) from exc
        merged = [v for v in _ORDER if v in {*violations, *judged.violations}]
        all_spans = [*spans, *[s for s in judged.spans if s not in spans]][:10]
        return BoundaryOutputResult(ok=not merged, violations=merged, spans=all_spans)

    def rewrite(self, ctx: SessionContext, draft: str, spans: list[str], lang: str, problems: list[str]) -> str | None:
        """Ask for one rewrite that removes the flagged spans. Returns None if the model cannot."""
        try:
            return self.call_llm(
                ctx,
                RewriteOutput,
                step="rewrite",
                temperature=0.0,
                draft=draft,
                flagged_spans=spans,
                problems=problems,
                lang=lang,
            ).text
        except (LLMError, TimeoutError):
            return None

    # -- refusal ---------------------------------------------------------------------------

    def refusal_text(self, ctx: SessionContext, violations: list[Violation], lang: str) -> str:
        """Reviewed refusal templates for each distinct violation, plus the disclaimer (spec section 9)."""
        box = self.toolbox(ctx)
        keys: list[str] = []
        for v in violations:
            key = _REFUSAL_KEY[v]
            if key not in keys:
                keys.append(key)
        if not keys:
            keys = ["cannot_answer"]
        parts = [box.call("get_safety_text", key=k, lang=lang) for k in keys]
        parts.append(box.call("get_safety_text", key="disclaimer", lang=lang))
        return "\n\n".join(parts)
