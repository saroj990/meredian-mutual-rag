"""One audit record per question (design Section 2.5). The app's database user can
only insert and read this table; it cannot update or delete rows."""

from __future__ import annotations

import uuid

from psycopg.types.json import Jsonb

from .db import pool


async def record(*, request_id: uuid.UUID, user_id: str, mode: str, question: str, answer: str,
                 message_id: uuid.UUID | None = None, chunk_ids: list[str] | None = None,
                 doc_versions: list[str] | None = None, tool_calls: list[dict] | None = None,
                 model: str | None = None, status: str | None = None, latency_ms: int | None = None,
                 ttft_ms: int | None = None, tokens_in: int | None = None, tokens_out: int | None = None) -> None:
    async with pool().connection() as conn:
        await conn.execute(
            """INSERT INTO audit (request_id, user_id, message_id, mode, question, answer, chunk_ids, doc_versions,
                   tool_calls, model, status, latency_ms, ttft_ms, tokens_in, tokens_out)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (request_id, user_id, message_id, mode, question, answer, chunk_ids or [], doc_versions or [],
             Jsonb(tool_calls or []), model, status, latency_ms, ttft_ms, tokens_in, tokens_out),
        )
