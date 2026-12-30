"""Claim card and claim documents for the UI. Access goes through the same three
checks as the assistant (claims.fetch_claim); personal data is masked."""

from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from .. import claims
from ..acl import UserContext, current_user
from ..guard import clean

router = APIRouter(prefix="/api/claims")


@router.get("/{claim_id}")
async def claim_card(claim_id: str, user: UserContext = Depends(current_user)):
    return claims.header(await claims.fetch_or_404(user, claim_id.upper()))


@router.get("/{claim_id}/documents/{doc_id}", response_class=PlainTextResponse)
async def claim_document(claim_id: str, doc_id: str, user: UserContext = Depends(current_user)):
    b = await claims.fetch_or_404(user, claim_id.upper())
    if doc_id == "record":
        return claims.record_text(b)
    if doc_id == "checks":
        return claims.assessment_text(claims.assess(b.claim))
    if doc_id not in {d["doc_id"] for d in b.claim["documents"]}:
        raise HTTPException(404, "Document not found")
    try:
        text = (await claims._get(user, f"/claims/{b.claim['claim_id']}/documents/{doc_id}", [])).text
    except (claims.ClaimNotAvailable, httpx.HTTPError):
        raise HTTPException(404, "Document not found")
    # Shown as the model saw it: masked, with instructions to an AI marked.
    return clean(claims.mask(text)).text
