"""Shared test helpers.

`make test` runs inside the app container: Postgres and the mock claims API are
reachable; Ollama is not needed. The fake LLM returns scripted answers, and for
search it returns the stored embedding of a chosen chunk, so retrieval is
deterministic.

Tests that need indexed documents are skipped if `make ingest` has not run.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import AsyncIterator

import pytest
import pytest_asyncio

from claims_assistant import db
from claims_assistant.llm import ChatResult, StreamEvent, set_llm

ROOT = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parents[2] / "data")).parent
DATA = ROOT / "data"
POLICIES = DATA / "sample_policies"


class FakeLLM:
    """Records every prompt; answers with `reply` (a string, or a function of the messages)."""

    model = "fake-llm"

    def __init__(self, reply="", query_vectors: dict[str, list[float]] | None = None):
        self.reply = reply
        self.query_vectors = query_vectors or {}
        self.prompts: list[list[dict]] = []

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        for key, vec in self.query_vectors.items():
            if key in text:
                return vec
        return self._vec(text)

    @staticmethod
    def _vec(text: str) -> list[float]:
        v = [0.0] * 768
        for i, ch in enumerate(text.encode()[:768]):
            v[i] = (ch % 13) / 13 + 0.01
        return v

    def _text(self, messages: list[dict]) -> str:
        return self.reply(messages) if callable(self.reply) else self.reply

    async def chat_stream(self, messages: list[dict], **opts) -> AsyncIterator[StreamEvent]:
        self.prompts.append(messages)
        text = self._text(messages)
        for i in range(0, len(text), 12):
            yield StreamEvent(text=text[i:i + 12])
        yield StreamEvent(done=True, result=ChatResult(text=text, tokens_in=100, tokens_out=20, ttft_ms=1,
                                                       latency_ms=2, model=self.model))

    async def chat(self, messages: list[dict], **opts) -> ChatResult:
        self.prompts.append(messages)
        return ChatResult(text=self._text(messages), model=self.model)


@pytest_asyncio.fixture
async def pg():
    """An open connection pool, or skip when Postgres is not reachable."""
    try:
        await db.open_pool()
        async with db.pool().connection() as conn:
            await conn.execute("SELECT 1")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Postgres not reachable: {e}")
    yield db.pool()
    await db.close_pool()


@pytest_asyncio.fixture
async def indexed(pg):
    """Skip unless the sample policies are indexed (make ingest)."""
    async with pg.connection() as conn:
        n = (await (await conn.execute("SELECT count(*) AS n FROM documents WHERE status = 'active'")).fetchone())["n"]
    if n < 10:
        pytest.skip("Sample policies are not indexed: run `make ingest` first")
    return pg


async def chunk_vector(pool, chunk_id: str) -> list[float]:
    async with pool.connection() as conn:
        row = await (await conn.execute("SELECT embedding FROM chunks WHERE chunk_id = %s", (chunk_id,))).fetchone()
    assert row, f"chunk {chunk_id} not indexed"
    return [float(x) for x in row["embedding"]]


@pytest.fixture
def fake_llm():
    llm = FakeLLM()
    set_llm(llm)
    yield llm
    set_llm(None)


def unique(prefix: str) -> str:
    return f"{prefix}-{time.time_ns()}"
