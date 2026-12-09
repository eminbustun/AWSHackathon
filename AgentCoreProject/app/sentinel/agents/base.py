"""Shared helpers for agents.

Conventions (AGENT_SPEC 5.1): structured output with a Pydantic schema, temperature 0 for classifiers
and extractors and 0.3 for writers, English system prompts in `agents/prompts/<agent_id>.md`, untrusted
text passed as quoted JSON data.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, TypeVar

from pydantic import BaseModel

from common.contracts import Citation, KnowledgeAnswer
from common.llm import ImageData, Tier
from common.text import render_input
from tools.policy import PolicyHook
from tools.runtime import Runtime, SessionContext
from tools.toolbox import ToolBox

T = TypeVar("T", bound=BaseModel)

LANG_NAMES = {"en": "English", "tr": "Turkish", "ar": "Arabic"}


class BaseAgent:
    agent_id: str = ""
    tier: Tier = "light"
    temperature: float = 0.0  # 0 for classifiers and extractors, 0.3 for writers
    guardrail: bool = False  # apply the Bedrock guardrail to this agent's model calls

    def __init__(self, rt: Runtime):
        self.rt = rt

    def toolbox(self, ctx: SessionContext) -> ToolBox:
        return ToolBox(self.rt, ctx, self.agent_id)

    def call_llm(
        self,
        ctx: SessionContext,
        schema: type[T],
        *,
        step: str | None = None,
        tier: Tier | None = None,
        temperature: float | None = None,
        tools: Sequence[Any] = (),
        images: Sequence[ImageData] = (),
        **fields: Any,
    ) -> T:
        """One model step. `fields` become the JSON user message. `step` selects `<agent_id>.<step>.md`."""
        prompt_id = f"{self.agent_id}.{step}" if step else self.agent_id
        hooks = [PolicyHook(self.rt, ctx, self.agent_id)] if tools else []
        return self.rt.llm.structured(
            agent_id=prompt_id,
            tier=tier or self.tier,
            schema=schema,
            user=render_input(**fields),
            temperature=self.temperature if temperature is None else temperature,
            tools=tools,
            hooks=hooks,
            images=images,
            guardrail=self.guardrail,
            trace={"case_id": ctx.case_id or "", "trace_id": ctx.trace_id},
        )


def merge_knowledge(answers: dict[str, KnowledgeAnswer]) -> tuple[list[dict[str, Any]], dict[str, Citation]]:
    """Combine several knowledge answers for one model prompt.

    Citation ids are namespaced per answer (`rf.c1`) so they stay unique. Returns the claims for the prompt
    (only from answers with sufficient evidence) and the id -> Citation map used to resolve the model's
    `citation_ids` back to real citations. Ids the model invents resolve to nothing.
    """
    claims_view: list[dict[str, Any]] = []
    cit_map: dict[str, Citation] = {}
    for tag, ans in answers.items():
        if ans.evidence != "sufficient":
            continue
        for c in ans.citations:
            cit_map[f"{tag}.{c.id}"] = c.model_copy(update={"id": f"{tag}.{c.id}"})
        for claim in ans.claims:
            claims_view.append({"topic": tag, "statement": claim.text, "citation_ids": [f"{tag}.{i}" for i in claim.citation_ids]})
    return claims_view, cit_map


def resolve_citations(ids: Sequence[str], cit_map: dict[str, Citation]) -> list[Citation]:
    seen: set[str] = set()
    out: list[Citation] = []
    for cid in ids:
        if cid in cit_map and cid not in seen:
            seen.add(cid)
            out.append(cit_map[cid])
    return out
