"""Agent 10: `interaction_agent`. Flags medication interactions from the reference. Never approves.

Step 1 (code): map each medication to its classes with the lexicon. The reference rules work on classes, so
classes are the join key, and the candidate rules are chosen by code. Step 2: the knowledge agent returns the
reference text for each candidate rule with citations. A rule without a citation is not flagged (P4).
Step 3: the model writes one plain-language flag per match in the user's language.

The coverage note and the "confirm with a pharmacist or doctor" closing always come from the reviewed
catalog. `serious` is set only for rules the reference marks serious (none today, see data/interaction_rules.json).
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import Field

from common.contracts import InteractionFlag, InteractionResult, KnowledgeAnswer, Strict
from common.llm import LLMError
from common.text import fold
from common.records import DrugInfo
from tools.runtime import SessionContext

from .base import BaseAgent

RULES_PATH = Path(__file__).resolve().parent.parent / "data" / "interaction_rules.json"


@dataclass(frozen=True)
class DrugRef:
    name: str
    generic: str | None
    classes: tuple[str, ...]
    is_new: bool = False


@dataclass
class RuleHit:
    rule_id: str
    drugs: list[DrugRef]
    kb_query: str
    serious: bool

    def involves_new(self) -> bool:
        return any(d.is_new for d in self.drugs)


class InteractionRules:
    def __init__(self, rules: list[dict[str, Any]]):
        self.rules = rules

    @classmethod
    def load(cls, path: Path | str = RULES_PATH) -> InteractionRules:
        with open(path, encoding="utf-8") as fh:
            return cls(json.load(fh)["rules"])

    def match(self, drugs: list[DrugRef], context: str = "") -> list[RuleHit]:
        ctx_text = fold(context)
        hits: dict[tuple[str, tuple[str, ...]], RuleHit] = {}

        def add(rule: dict[str, Any], involved: list[DrugRef]) -> None:
            key = (rule["rule_id"], tuple(sorted(d.name for d in involved)))
            hits.setdefault(
                key, RuleHit(rule["rule_id"], involved, rule["kb_query"], bool(rule.get("serious", False)))
            )

        for rule in self.rules:
            terms = rule.get("requires_context")
            if terms and not any(fold(t) in ctx_text for t in terms):
                continue
            kind = rule["kind"]
            if kind == "all_classes":
                involved: list[DrugRef] = []
                for cls_name in rule["classes"]:
                    pick = next((d for d in drugs if cls_name in d.classes and d not in involved), None)
                    if pick is None:
                        involved = []
                        break
                    involved.append(pick)
                if involved:
                    add(rule, involved)
            elif kind == "min_count_in_class":
                members = _distinct([d for d in drugs if rule["class"] in d.classes])
                if len(members) >= rule["count"]:
                    add(rule, members)
            elif kind == "same_class_pair":
                ignore = set(rule.get("ignore_classes", []))
                for cls_name in {c for d in drugs for c in d.classes} - ignore:
                    members = [d for d in drugs if cls_name in d.classes]
                    if len(members) >= 2:
                        add(rule, members)
        return list(hits.values())


def _distinct(drugs: list[DrugRef]) -> list[DrugRef]:
    seen: set[str] = set()
    out = []
    for d in drugs:
        key = d.generic or d.name
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


class FlagText(Strict):
    flag_id: str
    plain_text: str = Field(max_length=500)


class FlagTexts(Strict):
    items: list[FlagText]


class QuestionParse(Strict):
    drug_mentions: list[str] = Field(default_factory=list, max_length=8)


class InteractionAgent(BaseAgent):
    agent_id = "interaction_agent"
    tier = "standard"
    temperature = 0.3  # writes the plain-language flag text

    def __init__(self, rt, rules: InteractionRules | None = None):  # noqa: ANN001
        super().__init__(rt)
        self.rules = rules or InteractionRules.load()

    def check(
        self,
        ctx: SessionContext,
        *,
        new_names: list[str] | None = None,
        question: str | None = None,
        question_en: str | None = None,
        persist: bool = True,
    ) -> InteractionResult:
        """Check the active medication list, plus any new drug names and drugs mentioned in a question."""
        box = self.toolbox(ctx)
        lang = ctx.lang
        drugs: list[DrugRef] = []
        unrecognized: list[str] = []

        for med in box.call("get_medications"):
            if med.status == "stopped":
                continue
            info = box.call("lookup_drug", name=med.generic or med.name_display)
            if info is None and med.generic:
                info = box.call("lookup_drug", name=med.name_display)
            if info is None or med.status == "unverified":
                unrecognized.append(med.name_display)
            else:
                drugs.append(DrugRef(med.name_display, info.generic, tuple(info.classes)))

        new_infos: list[tuple[str, DrugInfo]] = []
        for name in new_names or []:
            info = box.call("lookup_drug", name=name)
            if info is None:
                unrecognized.append(name)
            else:
                new_infos.append((name, info))
        if question:
            for mention in self._question_drugs(ctx, question, question_en or question):
                info = box.call("lookup_drug", name=mention)
                if info is None:
                    unrecognized.append(mention)
                elif info.generic not in {i.generic for _, i in new_infos}:
                    new_infos.append((mention, info))
        for name, info in new_infos:
            if not any(d.generic == info.generic and not d.is_new for d in drugs):
                drugs.append(DrugRef(name, info.generic, tuple(info.classes), is_new=True))
            elif question:  # asked about a drug already on the list: still a question about it
                drugs = [DrugRef(d.name, d.generic, d.classes, True) if d.generic == info.generic else d for d in drugs]

        hits = self.rules.match(drugs, context=" ".join(filter(None, [question, question_en])))
        if question:
            hits = [h for h in hits if h.involves_new()]

        flags, reference_ok = self._flags(ctx, hits, lang)
        result = InteractionResult(
            flags=flags,
            coverage_note=box.call("get_safety_text", key="coverage_note", lang=lang),
            advice_closing=box.call("get_safety_text", key="interaction_closing", lang=lang),
            unrecognized=list(dict.fromkeys(unrecognized)),
            reference_available=reference_ok,
        )
        if persist and ctx.case is not None:
            box.call("update_case", field="interactions", value=flags)
        return result

    # ------------------------------------------------------------------

    def _question_drugs(self, ctx: SessionContext, question: str, question_en: str) -> list[str]:
        """Drug names in a question: lexicon scan first, then the model for names the lexicon lacks."""
        found = [i.matched_name for i in self.rt.lexicon.find_in_text(f"{question} {question_en}")]
        try:
            parsed = self.call_llm(ctx, QuestionParse, step="parse", temperature=0.0, question=question, question_en=question_en)
        except (LLMError, TimeoutError):
            return found
        covered = {fold(n) for n in found}
        return found + [m for m in parsed.drug_mentions if fold(m) not in covered]

    def _flags(self, ctx: SessionContext, hits: list[RuleHit], lang: str) -> tuple[list[InteractionFlag], bool]:
        if not hits:
            return [], True
        box = self.toolbox(ctx)
        queries = list(dict.fromkeys(h.kb_query for h in hits))
        with ThreadPoolExecutor(max_workers=min(4, len(queries))) as pool:
            answers = dict(
                zip(
                    queries,
                    pool.map(lambda q: box.call("ask_knowledge", question=q, domain="medication", lang=lang), queries),
                    strict=True,
                )
            )
        grounded: list[tuple[str, RuleHit, KnowledgeAnswer]] = []
        reference_ok = True
        for i, hit in enumerate(hits, 1):
            ans = answers[hit.kb_query]
            if ans.evidence == "sufficient" and ans.citations:
                grounded.append((f"f{i}", hit, ans))
            else:
                reference_ok = False  # no citation, no flag (P4)
        if not grounded:
            return [], reference_ok

        try:
            texts = self.call_llm(
                ctx,
                FlagTexts,
                step="text",
                lang=lang,
                flags=[
                    {
                        "flag_id": fid,
                        "rule_id": h.rule_id,
                        "drugs": [d.name for d in h.drugs],
                        "reference": a.answer,
                    }
                    for fid, h, a in grounded
                ],
            )
            written = {t.flag_id: t.plain_text.strip() for t in texts.items}
        except (LLMError, TimeoutError):
            written = {}

        flags = [
            InteractionFlag(
                drugs=[d.name for d in h.drugs],
                rule_id=h.rule_id,
                severity="serious" if h.serious else "review",
                # Fallback is the English reference sentence, shown only if the writer model failed.
                plain_text=written.get(fid) or a.answer,
                citation=a.citations[0],
            )
            for fid, h, a in grounded
        ]
        return flags, reference_ok
