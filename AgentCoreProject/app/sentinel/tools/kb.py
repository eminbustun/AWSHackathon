"""Knowledge base access: `search_kb` (AGENT_SPEC 4.7).

`BedrockKnowledgeBase` calls `bedrock-agent-runtime` Retrieve. `LocalDocKnowledgeBase` is a lexical
stand-in over `data/kb-docs` for tests and offline development. Both split by heading, which
matches the heading-aware chunking recommended in spec 4.8.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel

from common.config import Settings
from common.text import fold

DOMAIN_DOCS: dict[str, tuple[str, ...]] = {
    "triage": ("triage-guidelines.md",),
    "medication": ("medication-and-referral.md",),
    "referral": ("medication-and-referral.md",),
    "summary": ("medication-and-referral.md",),
}

DOCS_DIR = Path(__file__).resolve().parent.parent / "data" / "kb-docs"


class Passage(BaseModel):
    chunk_id: str
    doc: str
    heading: str = ""
    text: str
    score: float = 0.0


class KnowledgeBase(Protocol):
    @property
    def version(self) -> str: ...

    def retrieve(self, query: str, top_k: int = 6) -> list[Passage]: ...


_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*\S)\s*$", re.MULTILINE)


def heading_of(text: str) -> str:
    m = _HEADING.search(text)
    return m.group(1).strip() if m else ""


def in_domain(passage: Passage, domain: str) -> bool:
    return passage.doc in DOMAIN_DOCS[domain]


class BedrockKnowledgeBase:
    def __init__(self, settings: Settings, boto_session: Any | None = None):
        import boto3

        session = boto_session or boto3.Session(region_name=settings.region)
        self._client = session.client("bedrock-agent-runtime", region_name=settings.region)
        self._kb_id = settings.knowledge_base_id
        self._version = settings.kb_data_version

    @property
    def version(self) -> str:
        return self._version

    def retrieve(self, query: str, top_k: int = 6) -> list[Passage]:
        resp = self._client.retrieve(
            knowledgeBaseId=self._kb_id,
            retrievalQuery={"text": query},
            retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": top_k}},
        )
        out: list[Passage] = []
        for r in resp.get("retrievalResults", []):
            text = r.get("content", {}).get("text", "")
            uri = r.get("location", {}).get("s3Location", {}).get("uri", "")
            meta = r.get("metadata", {}) or {}
            chunk_id = str(meta.get("x-amz-bedrock-kb-chunk-id") or hashlib.sha1(text.encode()).hexdigest()[:16])
            out.append(
                Passage(
                    chunk_id=chunk_id,
                    doc=uri.rsplit("/", 1)[-1],
                    heading=heading_of(text),
                    text=text,
                    score=float(r.get("score", 0.0)),
                )
            )
        return out


_STOP = frozenset(
    "a an and are as at be by can for from has have how i in is it its of on or that the this to was what when "
    "which who with you your do does should my me not no".split()
)


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", fold(text))
    return [w[:-1] if len(w) > 4 and w.endswith("s") else w for w in words if w not in _STOP]


class LocalDocKnowledgeBase:
    """Heading-chunked lexical retrieval over local markdown files. For tests and offline work only."""

    def __init__(self, docs_dir: Path | str = DOCS_DIR, version: str = "local"):
        self._version = version
        self._chunks: list[Passage] = []
        for path in sorted(Path(docs_dir).glob("*.md")):
            self._chunks.extend(self._split(path.name, path.read_text(encoding="utf-8")))
        self._df = Counter(t for c in self._chunks for t in set(_tokens(c.text)))

    @property
    def version(self) -> str:
        return self._version

    @staticmethod
    def _split(doc: str, text: str) -> list[Passage]:
        parts = re.split(r"(?m)^(?=#{1,3}\s)", text)
        chunks: list[Passage] = []
        for i, part in enumerate(p for p in parts if p.strip()):
            heading = heading_of(part)
            if not heading and i == 0:
                continue
            chunks.append(
                Passage(
                    chunk_id=f"{doc}#{len(chunks)}",
                    doc=doc,
                    heading=heading,
                    text=part.strip(),
                )
            )
        return chunks

    def retrieve(self, query: str, top_k: int = 6) -> list[Passage]:
        q = Counter(_tokens(query))
        n = len(self._chunks)
        scored: list[Passage] = []
        for chunk in self._chunks:
            toks = Counter(_tokens(chunk.text) + _tokens(chunk.heading) * 2)
            score = sum(
                (1 + math.log(toks[t])) * math.log(1 + n / (1 + self._df.get(t, 0)))
                for t in q
                if t in toks
            )
            if score > 0:
                scored.append(chunk.model_copy(update={"score": round(score, 4)}))
        return sorted(scored, key=lambda p: p.score, reverse=True)[:top_k]
