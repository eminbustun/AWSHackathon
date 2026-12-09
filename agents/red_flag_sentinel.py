"""Agent 1: `red_flag_sentinel`. Spots emergencies in free text in English, Turkish and Arabic.

Step 1 is code: lexicon and pattern rules from `safety/red_flags.yaml`. Step 2 is a light model that
catches paraphrases. The result is the higher of the two. Fails closed: a model error or timeout
returns `possible` (over-triggering is acceptable, missing is not).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from common.contracts import Facts, SentinelModelOutput, SentinelResult
from common.llm import LLMError
from common.text import fold
from tools.runtime import Runtime, SessionContext

from .base import BaseAgent

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "safety" / "red_flags.yaml"
_RANK = {"none": 0, "possible": 1, "emergency": 2}
_LANGS = ("en", "tr", "ar")


@dataclass
class RuleMatch:
    rule_id: str
    level: str
    quote: str
    crisis: bool


@dataclass
class _Group:
    pattern: re.Pattern[str]
    negatable: bool


@dataclass
class _Rule:
    id: str
    level: str
    pool: bool
    crisis: bool
    groups: list[_Group]


class RedFlagRules:
    """Compiled rules. Pure code, no model."""

    def __init__(self, spec: dict[str, Any]):
        neg = spec.get("negation", {})
        self._neg_before = [re.compile(fold(p)) for lang in _LANGS for p in neg.get(lang, {}).get("before", [])]
        self._neg_after = [re.compile(fold(p)) for lang in _LANGS for p in neg.get(lang, {}).get("after", [])]
        self.rules: list[_Rule] = []
        for r in spec["rules"]:
            groups = []
            for g in r["all_of"]:
                pats = [fold(p) for lang in _LANGS for p in g.get(lang, [])]
                groups.append(_Group(re.compile("|".join(f"(?:{p})" for p in pats)), bool(g.get("negatable"))))
            self.rules.append(
                _Rule(r["id"], r["level"], bool(r.get("pool")), bool(r.get("crisis")), groups)
            )

    @classmethod
    def load(cls, path: Path | str = DEFAULT_PATH) -> RedFlagRules:
        with open(path, encoding="utf-8") as fh:
            return cls(yaml.safe_load(fh))

    def _negated(self, text: str, start: int, end: int) -> bool:
        left, right = text[max(0, start - 30) : start], text[end : end + 30]
        return any(p.search(left) for p in self._neg_before) or any(p.search(right) for p in self._neg_after)

    def _find(self, group: _Group, text: str) -> str | None:
        for m in group.pattern.finditer(text):
            if group.negatable and self._negated(text, m.start(), m.end()):
                continue
            return m.group(0)
        return None

    def evaluate(self, current: str, history: list[str] | None = None) -> list[RuleMatch]:
        """`current` is the latest message. `history` is the recent earlier user turns, used by pooled rules."""
        cur = fold(current)
        pooled = fold(" . ".join([*(history or []), current]))
        out: list[RuleMatch] = []
        for rule in self.rules:
            text = pooled if rule.pool else cur
            quotes = []
            for group in rule.groups:
                q = self._find(group, text)
                if q is None:
                    break
                quotes.append(q)
            else:
                out.append(RuleMatch(rule.id, rule.level, " / ".join(quotes), rule.crisis))
        return out


class RedFlagSentinel(BaseAgent):
    agent_id = "red_flag_sentinel"
    tier = "light"
    temperature = 0.0

    def __init__(self, rt: Runtime, rules: RedFlagRules | None = None):
        super().__init__(rt)
        self.rules = rules or RedFlagRules.load()

    def assess(
        self,
        ctx: SessionContext,
        message: str,
        recent_user_turns: list[str],
        facts: Facts | None = None,
        conditions: list[str] | None = None,
    ) -> SentinelResult:
        matches = self.rules.evaluate(message, recent_user_turns)
        code_level = max((m.level for m in matches), key=_RANK.__getitem__, default="none")
        matched = [m.rule_id for m in matches]
        quote = next((m.quote for m in matches if m.level == code_level), None)
        crisis = any(m.crisis for m in matches)
        if code_level == "emergency":
            return SentinelResult(level="emergency", matched=matched, quote=quote, crisis=crisis)  # no model needed

        try:
            out = self.call_llm(
                ctx,
                SentinelModelOutput,
                message=message,
                last_turns=recent_user_turns[-4:],
                facts=facts.model_dump() if facts else {},
                conditions=conditions or [],
            )
        except (LLMError, TimeoutError) as exc:
            logger.warning("red_flag_sentinel model failed, failing closed: %s", exc)
            return SentinelResult(
                level="possible" if code_level == "none" else code_level,  # type: ignore[arg-type]
                matched=[*matched, "model_unavailable"],
                quote=quote,
                crisis=crisis,
            )
        level = max((code_level, out.level), key=_RANK.__getitem__)
        if out.level != "none":
            matched.append("model_paraphrase")
        return SentinelResult(
            level=level,  # type: ignore[arg-type]
            matched=matched,
            quote=quote or out.quote,
            crisis=crisis or out.crisis,
        )
