"""Chat endpoints. Phase 0: a plain streamed reply from the model, no retrieval yet."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ..acl import UserContext, current_user
from ..llm import get_llm
from ..sse import sse, sse_response

router = APIRouter(prefix="/api")


class PlainChat(BaseModel):
    message: str


@router.post("/chat/plain")
async def plain_chat(body: PlainChat, user: UserContext = Depends(current_user)):
    async def gen():
        try:
            async for ev in get_llm().chat_stream([{"role": "user", "content": body.message}]):
                if ev.done:
                    r = ev.result
                    yield sse("done", {"tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
                                       "ttft_ms": r.ttft_ms, "latency_ms": r.latency_ms})
                else:
                    yield sse("token", {"text": ev.text})
        except Exception as e:  # noqa: BLE001
            yield sse("error", {"message": f"Model call failed: {type(e).__name__}"})
    return sse_response(gen())
