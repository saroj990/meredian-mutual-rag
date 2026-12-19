"""Upload and ingestion endpoints (admins only)."""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from ..acl import UserContext, current_user, require_admin
from ..config import settings
from ..db import pool
from ..ingestion import jobs
from ..ingestion.metadata import suggest, validate
from ..ingestion.worker import worker
from ..oplog import log_event

router = APIRouter(prefix="/api/ingest")
startup_hooks = [worker.start]
shutdown_hooks = [worker.stop]


async def _read_limited(upload: UploadFile) -> bytes:
    limit = settings.max_upload_mb * 1024 * 1024
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"{upload.filename}: larger than {settings.max_upload_mb} MB")
    return data


@router.post("/inspect")
async def inspect(file: UploadFile = File(...), user: UserContext = Depends(current_user)):
    """Suggested metadata for one PDF, so the upload form can pre-fill its row."""
    require_admin(user)
    data = await _read_limited(file)
    result = suggest(data, file.filename or "upload.pdf")
    m = result["metadata"]
    result["exists"] = False
    if m.get("doc_id") and m.get("version"):
        async with pool().connection() as conn:
            row = await (await conn.execute(
                "SELECT 1 FROM documents WHERE doc_id = %s AND version = %s AND status = 'active'",
                (m["doc_id"].upper(), m["version"]),
            )).fetchone()
        result["exists"] = row is not None
    return result


@router.post("/jobs")
async def create_job(
    files: list[UploadFile] = File(...),
    metadata: str = Form(..., description="JSON list, one object per file, in the same order"),
    user: UserContext = Depends(current_user),
):
    require_admin(user)
    if not 1 <= len(files) <= settings.max_upload_files:
        raise HTTPException(422, f"Upload between 1 and {settings.max_upload_files} files.")
    try:
        metas = json.loads(metadata)
        assert isinstance(metas, list) and len(metas) == len(files)
    except Exception:
        raise HTTPException(422, "metadata must be a JSON list with one object per file.")

    cleaned, problems = [], {}
    for i, (f, meta) in enumerate(zip(files, metas)):
        m, errs = validate(meta)
        if errs:
            problems[f.filename or f"file {i + 1}"] = errs
        cleaned.append((m, bool(meta.get("replace_existing"))))
    if problems:
        raise HTTPException(422, detail={"files": problems})

    upload_dir = settings.storage_dir / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for f, (m, replace) in zip(files, cleaned):
        data = await _read_limited(f)
        path = upload_dir / f"{uuid.uuid4()}.pdf"
        path.write_bytes(data)
        entries.append({"filename": f.filename or path.name, "file_path": str(path), "metadata": m,
                        "replace_existing": replace})

    job_id, item_ids = await jobs.create_job(user.user_id, entries)
    for item_id in item_ids:
        worker.enqueue(item_id)
    log_event("ingest_job", job_id=job_id, pages=len(item_ids))
    return await jobs.get_job(job_id)


@router.get("/jobs")
async def recent_jobs(user: UserContext = Depends(current_user)):
    require_admin(user)
    return await jobs.list_jobs()


@router.get("/jobs/{job_id}")
async def job_status(job_id: uuid.UUID, user: UserContext = Depends(current_user)):
    require_admin(user)
    job = await jobs.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


@router.post("/items/{item_id}/retry")
async def retry(item_id: uuid.UUID, user: UserContext = Depends(current_user)):
    require_admin(user)
    item = await jobs.get_item(item_id)
    if item is None:
        raise HTTPException(404, "Item not found")
    from pathlib import Path
    if not Path(item["file_path"]).exists():
        raise HTTPException(409, "The uploaded file is no longer available. Upload it again.")
    job_id = await jobs.reset_for_retry(item_id)
    if job_id is None:
        raise HTTPException(409, "Only failed or interrupted documents can be retried.")
    worker.enqueue(item_id)
    return await jobs.get_job(job_id)
