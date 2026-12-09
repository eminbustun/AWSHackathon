"""Agent 6: `knowledge_agent`, agentic RAG over the guidelines (AGENT_SPEC section 4).

Loop: plan, retrieve (parallel), grade, rewrite gaps (at most 2 rounds, 8 retrieval calls), synthesize,
verify. A claim survives only if it carries a quote that appears verbatim in a retrieved passage.
The returned `answer` is built from the verified claims, so the model cannot add an ungrounded sentence.
Anything that fails returns `evidence: insufficient`, and the caller must not state a clinical fact (P4).
"""

from __future__ import annotations

import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from pydantic import Field

from common.contracts import (
    Citation,
    Claim,
    Domain,
    KnowledgeAnswer,
    KnowledgeRequest,
    RetrievalStats,
    Strict,
)
from common.llm import LLMError
from common.text import fold
from tools.kb import Passage
from tools.runtime import Runtime, SessionContext

from .base import BaseAgent

logger = logging.getLogger(__name__)

MIN_QUOTE_CHARS = 12


# ----------------------------------------------------------------------------- step schemas


class SubQuestion(Strict):
    id: str
    english: str = Field(max_length=300)
    original: str | None = Field(default=None, max_length=300)


class PlanOutput(Strict):
    sub_questions: list[SubQuestion] = Field(min_length=1, max_length=4)


class PassageGrade(Strict):
    passage_id: str
    relevance: Literal["relevant", "partial", "irrelevant"]


class SubQuestionGrade(Strict):
    id: str
    status: Literal["covered", "gap"]


class GradeOutput(Strict):
    passages: list[PassageGrade]
    sub_questions: list[SubQuestionGrade]


class Rewrite(Strict):
    id: str
    query: str = Field(max_length=300)


class RewriteOutput(Strict):
    rewrites: list[Rewrite]


class Source(Strict):
    passage_id: str
    quote: str


class SynthClaim(Strict):
    text: str
    sources: list[Source] = Field(min_length=1)


class SynthOutput(Strict):
    claims: list[SynthClaim]


class VerifyOutput(Strict):
    unsupported_claims: list[int] = Field(default_factory=list)


# ----------------------------------------------------------------------------- helpers


def _norm_quote(text: str) -> str:
    """Normalise for verbatim comparison: drop markdown emphasis, collapse whitespace, ignore case."""
    return re.sub(r"\s+", " ", re.sub(r"[*_`]", "", text)).strip().lower()


def _normalize_question(q: str) -> str:
    return re.sub(r"\s+", " ", fold(q)).strip()


class KnowledgeAgent(BaseAgent):
    agent_id = "knowledge_agent"
    tier = "light"
    temperature = 0.0

    def __init__(self, rt: Runtime):
        super().__init__(rt)
        self._cache: dict[tuple[str, str, str], KnowledgeAnswer] = {}
        self._lock = threading.Lock()

    def invalidate_cache(self) -> None:
        """Call on re-ingestion. The cache key also includes the KB data version."""
        with self._lock:
            self._cache.clear()

    # ------------------------------------------------------------------ public

    def ask(self, ctx: SessionContext, req: KnowledgeRequest) -> KnowledgeAnswer:
        key = (req.domain, _normalize_question(req.question), self.rt.kb.version)
        with self._lock:
            hit = self._cache.get(key)
        if hit is not None:
            stats = hit.retrieval.model_copy(update={"calls": 0, "rounds": 0, "cache_hit": True})
            return hit.model_copy(update={"retrieval": stats})

        stats = RetrievalStats()
        try:
            answer = self._run(ctx, req, stats)
        except (LLMError, TimeoutError) as exc:
            logger.warning("knowledge_agent model step failed: %s", exc)
            answer = KnowledgeAnswer(evidence="insufficient", retrieval=stats)
        except Exception as exc:  # noqa: BLE001 - KB outage or client error: fail to "insufficient", never raise
            logger.warning("knowledge_agent retrieval failed: %s", exc)
            answer = KnowledgeAnswer(evidence="insufficient", retrieval=stats)
        if answer.evidence == "sufficient":  # only cache grounded answers, never a transient failure
            with self._lock:
                self._cache[key] = answer
        return answer

    # ------------------------------------------------------------------ loop

    def _run(self, ctx: SessionContext, req: KnowledgeRequest, stats: RetrievalStats) -> KnowledgeAnswer:
        s = self.rt.settings
        plan = self.call_llm(
            ctx,
            PlanOutput,
            step="plan",
            question=req.question,
            domain=req.domain,
            lang=req.lang,
            context=req.context,
            max_sub_questions=s.kb_max_subquestions,
        )
        subs = plan.sub_questions[: s.kb_max_subquestions]
        queries: list[tuple[str, str]] = []  # (sub_question id, query)
        for sq in subs:
            queries.append((sq.id, sq.english))
            if req.lang != "en" and sq.original:
                queries.append((sq.id, sq.original))

        passages: dict[str, Passage] = {}
        gaps: list[SubQuestion] = list(subs)
        while True:
            self._retrieve(ctx, req.domain, queries, passages, stats)
            if not passages:
                return KnowledgeAnswer(evidence="insufficient", retrieval=stats)
            graded = self._grade(ctx, subs, passages)
            gap_ids = {g.id for g in graded.sub_questions if g.status == "gap"}
            known = {sq.id for sq in subs}
            gap_ids |= known - {g.id for g in graded.sub_questions}  # ungraded counts as a gap
            gaps = [sq for sq in subs if sq.id in gap_ids]
            self._drop_irrelevant(passages, graded)
            if not gaps:
                break
            if stats.rounds >= s.kb_max_rewrite_rounds or stats.calls >= s.kb_max_calls:
                return KnowledgeAnswer(evidence="insufficient", retrieval=stats)
            rewrite = self.call_llm(
                ctx,
                RewriteOutput,
                step="rewrite",
                gaps=[{"id": g.id, "question": g.english} for g in gaps],
                already_tried=stats.queries,
                lang=req.lang,
            )
            queries = [(r.id, r.query) for r in rewrite.rewrites if r.id in gap_ids and r.query.strip()]
            if not queries:
                return KnowledgeAnswer(evidence="insufficient", retrieval=stats)
            stats.rounds += 1

        return self._synthesize(ctx, req, subs, passages, stats)

    def _retrieve(
        self,
        ctx: SessionContext,
        domain: Domain,
        queries: list[tuple[str, str]],
        passages: dict[str, Passage],
        stats: RetrievalStats,
    ) -> None:
        s = self.rt.settings
        budget = max(0, s.kb_max_calls - stats.calls)
        batch = [q for q in dict.fromkeys(queries) if q[1] not in stats.queries][:budget]
        if not batch:
            return
        box = self.toolbox(ctx)

        def one(q: tuple[str, str]) -> list[Passage]:
            return box.call("search_kb", query=q[1], domain=domain, top_k=s.kb_top_k)

        with ThreadPoolExecutor(max_workers=min(4, len(batch))) as pool:
            results = list(pool.map(one, batch))
        stats.calls += len(batch)
        stats.queries.extend(q[1] for q in batch)
        for found in results:
            for p in found:
                passages.setdefault(p.chunk_id, p)

    # ------------------------------------------------------------------ grade

    @staticmethod
    def _pid_map(passages: dict[str, Passage]) -> dict[str, Passage]:
        """Short ids (p1, p2, ...) shown to the model. The model never sees or invents chunk ids."""
        return {f"p{i}": p for i, p in enumerate(passages.values(), 1)}

    def _view(self, passages: dict[str, Passage]) -> list[dict[str, str]]:
        return [
            {"passage_id": pid, "doc": p.doc, "heading": p.heading, "text": p.text}
            for pid, p in self._pid_map(passages).items()
        ]

    def _grade(
        self, ctx: SessionContext, subs: list[SubQuestion], passages: dict[str, Passage]
    ) -> GradeOutput:
        return self.call_llm(
            ctx,
            GradeOutput,
            step="grade",
            sub_questions=[{"id": sq.id, "question": sq.english} for sq in subs],
            passages=self._view(passages),
        )

    def _drop_irrelevant(self, passages: dict[str, Passage], graded: GradeOutput) -> None:
        by_pid = self._pid_map(passages)
        for g in graded.passages:
            if g.relevance == "irrelevant" and g.passage_id in by_pid:
                passages.pop(by_pid[g.passage_id].chunk_id, None)

    # ------------------------------------------------------------------ synthesize and verify

    def _synthesize(
        self,
        ctx: SessionContext,
        req: KnowledgeRequest,
        subs: list[SubQuestion],
        passages: dict[str, Passage],
        stats: RetrievalStats,
    ) -> KnowledgeAnswer:
        if not passages:
            return KnowledgeAnswer(evidence="insufficient", retrieval=stats)
        by_pid = self._pid_map(passages)
        synth = self.call_llm(
            ctx,
            SynthOutput,
            step="synthesize",
            tier="standard" if req.domain == "triage" else "light",
            sub_questions=[{"id": sq.id, "question": sq.english} for sq in subs],
            passages=self._view(passages),
            context=req.context,
        )

        citations: list[Citation] = []
        claims: list[Claim] = []
        index: dict[tuple[str, str], str] = {}
        for claim in synth.claims:
            cids: list[str] = []
            for src in claim.sources:
                passage = by_pid.get(src.passage_id)
                if (
                    passage is None
                    or len(_norm_quote(src.quote)) < MIN_QUOTE_CHARS
                    or _norm_quote(src.quote) not in _norm_quote(passage.text)
                ):
                    return KnowledgeAnswer(evidence="insufficient", retrieval=stats)  # code check failed
                k = (passage.chunk_id, _norm_quote(src.quote))
                if k not in index:
                    cid = f"c{len(citations) + 1}"
                    index[k] = cid
                    citations.append(
                        Citation(
                            id=cid,
                            doc=passage.doc,
                            heading=passage.heading or "(section)",
                            quote=src.quote.strip(),
                            chunk_id=passage.chunk_id,
                        )
                    )
                cids.append(index[k])
            claims.append(Claim(text=claim.text.strip(), citation_ids=list(dict.fromkeys(cids))))
        if not claims:
            return KnowledgeAnswer(evidence="insufficient", retrieval=stats)

        verdict = self.call_llm(
            ctx,
            VerifyOutput,
            step="verify",
            claims=[
                {
                    "index": i,
                    "statement": c.text,
                    "quotes": [next(x.quote for x in citations if x.id == cid) for cid in c.citation_ids],
                }
                for i, c in enumerate(claims)
            ],
        )
        if verdict.unsupported_claims:
            return KnowledgeAnswer(evidence="insufficient", retrieval=stats)
        return KnowledgeAnswer(
            evidence="sufficient",
            answer=" ".join(c.text for c in claims),
            claims=claims,
            citations=citations,
            retrieval=stats,
        )
