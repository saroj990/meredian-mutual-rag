"""Document library, clause text and PDF downloads. Every endpoint checks that the
user may see the document (same branch/product rule as search): a citation cannot
be used to open another branch's document."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from ..acl import UserContext, current_user, scope_filter
from ..config import settings
from ..db import pool

router = APIRouter(prefix="/api")


async def visible_document(user: UserContext, doc_id: str, version: str) -> dict:
    async with pool().connection() as conn:
        doc = await (await conn.execute(
            "SELECT * FROM documents WHERE doc_id = %s AND version = %s AND status = 'active'", (doc_id, version)
        )).fetchone()
    if doc is None or not user.can_see(doc["product_line"], doc["branch"]):
        raise HTTPException(404, "Document not found")  # same answer whether hidden or missing
    return doc


@router.get("/documents")
async def list_documents(user: UserContext = Depends(current_user)):
    where, params = scope_filter(user, "d")
    async with pool().connection() as conn:
        return await (await conn.execute(
            f"""SELECT doc_id, version, title, product_line, uin, branch, effective_from, effective_to,
                       pages, chunk_count, parse_mode, ingested_at
                FROM documents d WHERE d.status = 'active' AND {where}
                ORDER BY d.product_line, d.doc_id, d.version""",
            params,
        )).fetchall()


@router.get("/documents/{doc_id}/versions/{version}/chunks")
async def document_chunks(doc_id: str, version: str, user: UserContext = Depends(current_user)):
    doc = await visible_document(user, doc_id, version)
    async with pool().connection() as conn:
        chunks = await (await conn.execute(
            """SELECT chunk_id, clause_no, clause_title, breadcrumb, page_start, page_end, text
               FROM chunks WHERE doc_id = %s AND version = %s ORDER BY seq""",
            (doc_id, version),
        )).fetchall()
    return {"document": doc, "chunks": chunks}


@router.get("/documents/{doc_id}/versions/{version}/file")
async def document_file(doc_id: str, version: str, user: UserContext = Depends(current_user)):
    doc = await visible_document(user, doc_id, version)
    path = (settings.data_dir / doc["file_path"]).resolve()
    if not path.is_file() or settings.data_dir.resolve() not in path.parents:
        raise HTTPException(404, "File not found")
    return FileResponse(path, media_type="application/pdf", filename=f"{doc_id}_{version}.pdf",
                        content_disposition_type="inline")


@router.get("/clauses/{chunk_id}")
async def clause(chunk_id: str, user: UserContext = Depends(current_user)):
    async with pool().connection() as conn:
        row = await (await conn.execute(
            """SELECT c.chunk_id, c.doc_id, c.version, c.title, c.product_line, c.branch, c.clause_no,
                      c.clause_title, c.breadcrumb, c.page_start, c.page_end, c.text,
                      c.effective_from, c.effective_to
               FROM chunks c JOIN documents d USING (doc_id, version)
               WHERE c.chunk_id = %s AND d.status = 'active'""",
            (chunk_id,),
        )).fetchone()
    if row is None or not user.can_see(row["product_line"], row["branch"]):
        raise HTTPException(404, "Clause not found")
    return row
