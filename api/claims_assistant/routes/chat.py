"""Conversations and messages. Answers stream back as Server-Sent Events."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import claims, conversations
from ..acl import UserContext, current_user
from ..llm import get_llm
from ..policy_qa import handle_policy_message
from ..sse import sse, sse_response

router = APIRouter(prefix="/api")

Mode = Literal["policy", "summary", "status", "draft"]
Language = Literal["en", "hi"]


class NewConversation(BaseModel):
    mode: Mode = "policy"
    claim_id: str | None = Field(default=None, max_length=40)


class NewMessage(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    as_of: str | None = Field(default=None, description="Policy start date, YYYY-MM-DD (policy mode)")
    language: Language = "en"


class Feedback(BaseModel):
    rating: Literal["up", "down"]
    reason: str | None = Field(default=None, max_length=200)


@router.get("/conversations")
async def list_conversations(user: UserContext = Depends(current_user)):
    return await conversations.list_for(user.user_id)


@router.post("/conversations")
async def create_conversation(body: NewConversation, user: UserContext = Depends(current_user)):
    if body.mode != "policy" and not body.claim_id:
        raise HTTPException(422, "Enter a claim ID for claim summaries, status and drafts.")
    claim_id = body.claim_id.strip().upper() if body.claim_id else None
    if claim_id:
        await claims.fetch_or_404(user, claim_id)  # the user must be allowed to see the claim
    title = "New conversation" if body.mode == "policy" else f"{body.mode.capitalize()} · {claim_id}"
    return await conversations.create(user.user_id, body.mode, claim_id, title)


@router.get("/conversations/{conversation_id}")
async def get_conversation(conversation_id: uuid.UUID, user: UserContext = Depends(current_user)):
    conv = await conversations.get_owned(user.user_id, conversation_id)
    conv["messages"] = await conversations.messages(conversation_id)
    return conv


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: uuid.UUID, user: UserContext = Depends(current_user)):
    await conversations.delete_owned(user.user_id, conversation_id)  # audit rows stay


@router.post("/conversations/{conversation_id}/messages")
async def post_message(conversation_id: uuid.UUID, body: NewMessage, user: UserContext = Depends(current_user)):
    conv = await conversations.get_owned(user.user_id, conversation_id)
    if conv["mode"] == "policy":
        events = handle_policy_message(user, conversation_id, body.content.strip(), body.as_of, get_llm(), body.language)
    else:
        events = claims.handle_claim_message(user, conv, body.content.strip(), get_llm(), body.language)

    async def gen():
        async for event, data in events:
            yield sse(event, data)

    return sse_response(gen())


@router.post("/messages/{message_id}/feedback", status_code=204)
async def feedback(message_id: uuid.UUID, body: Feedback, user: UserContext = Depends(current_user)):
    await conversations.set_feedback(user.user_id, message_id, body.model_dump())
