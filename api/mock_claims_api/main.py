"""Mock of the on-premises claims REST API (design Section 2.3), with synthetic data.

It runs as its own service and does its own access check, independent of the
assistant backend, so "defence in depth" can be tested:

  X-Service-Key   must match CLAIMS_API_KEY, otherwise 401
  X-Acting-User   the handler the call is made for; their branch and product
                  lines (data/users.yaml) must match the claim, otherwise 403

Endpoints (read-only; nothing can be changed through this API):
  GET /claims/{claim_id}
  GET /claims/{claim_id}/payments
  GET /claims/{claim_id}/documents
  GET /claims/{claim_id}/documents/{doc_id}     plain text of one document
  GET /health
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

import yaml
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import PlainTextResponse

DATA = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
SERVICE_KEY = os.environ.get("CLAIMS_API_KEY", "local-service-key")
ID_RE = re.compile(r"^CLM-[A-Z]{3}-\d{4}$")
DOC_RE = re.compile(r"^[a-z_]+(_\d+)?$")

app = FastAPI(title="Mock claims API (synthetic data)", docs_url="/docs")


@lru_cache
def claims() -> dict[str, dict]:
    data = json.loads((DATA / "claims" / "claims.json").read_text())
    return {c["claim_id"]: c for c in data["claims"]}


@lru_cache
def users() -> dict[str, dict]:
    return {u["user_id"]: u for u in yaml.safe_load((DATA / "users.yaml").read_text())["users"]}


def caller(x_service_key: str | None = Header(default=None), x_acting_user: str | None = Header(default=None)) -> dict:
    if x_service_key != SERVICE_KEY:
        raise HTTPException(401, "Invalid service key")
    user = users().get(x_acting_user or "")
    if user is None:
        raise HTTPException(403, "Unknown acting user")
    return user


def claim_for(claim_id: str, user: dict) -> dict:
    if not ID_RE.match(claim_id):
        raise HTTPException(404, "Claim not found")
    c = claims().get(claim_id)
    if c is None:
        raise HTTPException(404, "Claim not found")
    if c["branch"] not in user["branches"] or c["product_line"] not in user["product_lines"]:
        raise HTTPException(403, "The acting user is not allowed to see this claim")
    return c


@app.get("/health")
def health():
    return {"ok": True, "claims": len(claims())}


@app.get("/claims/{claim_id}")
def get_claim(claim_id: str, user: dict = Depends(caller)):
    c = claim_for(claim_id, user)
    return {k: v for k, v in c.items() if k not in ("payments",)}


@app.get("/claims/{claim_id}/payments")
def get_payments(claim_id: str, user: dict = Depends(caller)):
    return claim_for(claim_id, user)["payments"]


@app.get("/claims/{claim_id}/documents")
def list_documents(claim_id: str, user: dict = Depends(caller)):
    return claim_for(claim_id, user)["documents"]


@app.get("/claims/{claim_id}/documents/{doc_id}", response_class=PlainTextResponse)
def get_document(claim_id: str, doc_id: str, user: dict = Depends(caller)):
    c = claim_for(claim_id, user)
    if not DOC_RE.match(doc_id) or doc_id not in {d["doc_id"] for d in c["documents"]}:
        raise HTTPException(404, "Document not found")
    return (DATA / "claims" / "files" / claim_id / f"{doc_id}.txt").read_text()
