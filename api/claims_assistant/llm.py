"""LLM client. Ollama locally; a Bedrock client would implement the same interface.

Settings that matter (plan Section 3):
- num_ctx is set on every call, because Ollama's default context silently cuts long prompts.
- think=False for Qwen3, so the first words are not delayed by hidden reasoning.
- nomic-embed-text needs "search_document: " / "search_query: " prefixes.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Protocol

import httpx

from .config import settings


@dataclass
class ChatResult:
    text: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    ttft_ms: int | None = None
    latency_ms: int = 0
    model: str = ""
    truncated: bool = False  # prompt filled the whole context window


@dataclass
class StreamEvent:
    """One piece of a streamed reply; the last event has done=True and the totals."""
    text: str = ""
    done: bool = False
    result: ChatResult | None = None


class LLMClient(Protocol):
    model: str

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    async def embed_query(self, text: str) -> list[float]: ...
    def chat_stream(self, messages: list[dict], **opts) -> AsyncIterator[StreamEvent]: ...
    async def chat(self, messages: list[dict], **opts) -> ChatResult: ...


class OllamaClient:
    def __init__(self, base_url: str | None = None, model: str | None = None, embed_model: str | None = None):
        self.base_url = (base_url or settings.ollama_url).rstrip("/")
        self.model = model or settings.chat_model
        self.embed_model = embed_model or settings.embed_model
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=5.0))

    async def aclose(self) -> None:
        await self._http.aclose()

    # ---------- embeddings ----------

    async def _embed(self, inputs: list[str]) -> list[list[float]]:
        r = await self._http.post(
            f"{self.base_url}/api/embed",
            json={"model": self.embed_model, "input": inputs, "keep_alive": settings.keep_alive,
                  "options": {"num_ctx": 2048}},
        )
        r.raise_for_status()
        return r.json()["embeddings"]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._embed([f"search_document: {t}" for t in texts])

    async def embed_query(self, text: str) -> list[float]:
        return (await self._embed([f"search_query: {text}"]))[0]

    # ---------- chat ----------

    def _payload(self, messages: list[dict], stream: bool, fmt: str | dict | None = None,
                 num_predict: int | None = None) -> dict:
        options = {"num_ctx": settings.num_ctx, "temperature": settings.temperature, "seed": settings.seed}
        if num_predict:
            options["num_predict"] = num_predict
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            "think": False,
            "keep_alive": settings.keep_alive,
            "options": options,
        }
        if fmt is not None:
            payload["format"] = fmt
        return payload

    def _result_from_final(self, final: dict, text: str, start: float, ttft_ms: int | None) -> ChatResult:
        tokens_in = final.get("prompt_eval_count", 0) or 0
        return ChatResult(
            text=text,
            tokens_in=tokens_in,
            tokens_out=final.get("eval_count", 0) or 0,
            ttft_ms=ttft_ms,
            latency_ms=int((time.perf_counter() - start) * 1000),
            model=self.model,
            truncated=tokens_in >= settings.num_ctx,
        )

    async def chat_stream(self, messages: list[dict], **opts) -> AsyncIterator[StreamEvent]:
        start = time.perf_counter()
        ttft_ms = None
        parts: list[str] = []
        async with self._http.stream("POST", f"{self.base_url}/api/chat",
                                     json=self._payload(messages, True, **opts)) as r:
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                if "error" in chunk:
                    raise RuntimeError(chunk["error"])
                piece = chunk.get("message", {}).get("content", "")
                if piece:
                    if ttft_ms is None:
                        ttft_ms = int((time.perf_counter() - start) * 1000)
                    parts.append(piece)
                    yield StreamEvent(text=piece)
                if chunk.get("done"):
                    yield StreamEvent(done=True, result=self._result_from_final(chunk, "".join(parts), start, ttft_ms))
                    return

    async def chat(self, messages: list[dict], **opts) -> ChatResult:
        start = time.perf_counter()
        r = await self._http.post(f"{self.base_url}/api/chat", json=self._payload(messages, False, **opts))
        r.raise_for_status()
        data = r.json()
        text = data.get("message", {}).get("content", "")
        return self._result_from_final(data, text, start, None)

    # ---------- health ----------

    async def installed_models(self) -> list[str]:
        r = await self._http.get(f"{self.base_url}/api/tags", timeout=5.0)
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]


_client: OllamaClient | None = None


def get_llm() -> LLMClient:
    global _client
    if _client is None:
        _client = OllamaClient()
    return _client


def set_llm(client: LLMClient | None) -> None:
    """Used by tests to install a fake client."""
    global _client
    _client = client  # type: ignore[assignment]
