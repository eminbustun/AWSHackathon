from __future__ import annotations

import pytest

from common.config import Settings
from common.safety_text import SafetyCatalog
from pipeline.bootstrap import build_pipeline, build_runtime
from tools.kb import LocalDocKnowledgeBase
from tools.language import HeuristicDetector
from tools.memory_repo import LocalCommitStub, MemoryRepository

from .fakes import NOW, FakeLLM


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def repo() -> MemoryRepository:
    return MemoryRepository.seeded(now=NOW)


@pytest.fixture
def rt(llm, repo):
    return build_runtime(
        Settings(),
        llm=llm,
        repo=repo,
        kb=LocalDocKnowledgeBase(),
        detector=HeuristicDetector(),
        clock=lambda: NOW,
    )


@pytest.fixture
def app(rt):
    pipeline, agents = build_pipeline(rt)
    return pipeline, agents


@pytest.fixture
def pipeline(app):
    return app[0]


@pytest.fixture
def commit(repo):
    return LocalCommitStub(repo, now=NOW)


@pytest.fixture
def catalog() -> SafetyCatalog:
    return SafetyCatalog.load()
