"""Conversations and messages. Every read and write is limited to the owner:
another user's conversation ID gives "not found"."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from .citations import strip_labels
from .config import settings
from .db import pool


async def list_for(user_id: str) -> list[dict]:
    async with pool().connection() as conn:
        return await (await conn.execute(
            """SELECT conversation_id, mode, claim_id, title, updated_at FROM conversations
               WHERE user_id = %s ORDER BY updated_at DESC LIMIT 100""",
            (user_id,),
        )).fetchall()


async def create(user_id: str, mode: str, claim_id: str | None, title: str) -> dict:
    async with pool().connection() as conn:
        return await (await conn.execute(
            """INSERT INTO conversations (user_id, mode, claim_id, title) VALUES (%s, %s, %s, %s)
               RETURNING conversation_id, mode, claim_id, title, updated_at""",
            (user_id, mode, claim_id, title[:120]),
        )).fetchone()


async def get_owned(user_id: str, conversation_id: uuid.UUID) -> dict:
    async with pool().connection() as conn:
        conv = await (await conn.execute(
            """SELECT conversation_id, mode, claim_id, title, updated_at FROM conversations
               WHERE conversation_id = %s AND user_id = %s""",
            (conversation_id, user_id),
        )).fetchone()
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    return conv


async def messages(conversation_id: uuid.UUID) -> list[dict]:
    async with pool().connection() as conn:
        return await (await conn.execute(
            """SELECT message_id, role, content, status, citations, retrieved_chunk_ids, model,
                      tokens_in, tokens_out, ttft_ms, latency_ms, feedback, created_at
               FROM messages WHERE conversation_id = %s ORDER BY created_at""",
            (conversation_id,),
        )).fetchall()


async def history_for_prompt(conversation_id: uuid.UUID) -> list[dict]:
    """The last few turns, as plain question/answer text (about 1,000 tokens)."""
    rows = await messages(conversation_id)
    turns = [r for r in rows if r["status"] not in ("error",)][-2 * settings.history_turns:]
    out = []
    for r in turns:
        text = strip_labels(r["content"]) if r["role"] == "assistant" else r["content"]
        out.append({"role": r["role"], "content": text[:1500]})
    return out


async def add_message(conversation_id: uuid.UUID, role: str, content: str, **fields) -> uuid.UUID:
    cols = ["conversation_id", "role", "content"]
    vals: list = [conversation_id, role, content]
    for k, v in fields.items():
        cols.append(k)
        vals.append(Jsonb(v) if k in ("citations", "feedback") else v)
    async with pool().connection() as conn:
        row = await (await conn.execute(
            f"INSERT INTO messages ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(vals))}) RETURNING message_id",
            vals,
        )).fetchone()
        await conn.execute("UPDATE conversations SET updated_at = now() WHERE conversation_id = %s", (conversation_id,))
    return row["message_id"]


async def set_title_if_new(conversation_id: uuid.UUID, title: str) -> None:
    async with pool().connection() as conn:
        await conn.execute(
            "UPDATE conversations SET title = %s WHERE conversation_id = %s AND title = 'New conversation'",
            (title[:120], conversation_id),
        )


async def delete_owned(user_id: str, conversation_id: uuid.UUID) -> None:
    async with pool().connection() as conn:
        cur = await conn.execute(
            "DELETE FROM conversations WHERE conversation_id = %s AND user_id = %s", (conversation_id, user_id)
        )
    if cur.rowcount == 0:
        raise HTTPException(404, "Conversation not found")


async def set_feedback(user_id: str, message_id: uuid.UUID, feedback: dict) -> None:
    async with pool().connection() as conn:
        cur = await conn.execute(
            """UPDATE messages m SET feedback = %s FROM conversations c
               WHERE m.message_id = %s AND m.conversation_id = c.conversation_id AND c.user_id = %s
                 AND m.role = 'assistant'""",
            (Jsonb(feedback), message_id, user_id),
        )
    if cur.rowcount == 0:
        raise HTTPException(404, "Message not found")
