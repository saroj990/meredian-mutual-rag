"""Process one uploaded document: validate → extract text → find clauses → embed → index.

Progress is written to ingest_items as it goes. The document only becomes searchable
in the final step, where its chunks and its `active` status are written in one
transaction, so a half-processed document never appears in answers.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import pymupdf

from ..config import settings
from ..db import pool
from ..llm import LLMClient
from ..oplog import log_event
from . import jobs
from .clause_parser import ParseResult, has_text_layer, parse

# Share of the progress bar for each stage (plan Section 6.2).
P_EXTRACT_START, P_EXTRACT_END = 2, 20
P_CLAUSES = 30
P_EMBED_START, P_EMBED_END = 30, 90
P_INDEX = 90
THROTTLE_S = 0.4


class Stop(Exception):
    """Ends processing of a document with a final stage and a message for the user."""

    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage
        self.message = message


def breadcrumb(meta: dict, chunk) -> str:
    """e.g. "Private Car Package Policy (UIN …) › Section 2: Own Damage › 2.3 Compulsory Deductible amount" """
    head = f"{meta['title']} ({meta['uin']})" if meta.get("uin") else meta["title"]
    if not chunk.numbered:
        return f"{head} › {chunk.section}"
    label = chunk.clause_no.split("#")[0]
    if label.startswith("EXCL-"):
        label = f"Exclusion ({label[5:]})"
    elif label.isdigit():
        label = f"Clause {label}"
    title = f" {chunk.clause_title}" if chunk.clause_title else ""
    return f"{head} › {chunk.section} › {label}{title}"


def policy_path(doc_id: str, version: str) -> Path:
    return settings.storage_dir / "policies" / doc_id / f"{version}.pdf"


def _to_date(v) -> date | None:
    if not v:
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v))


async def process_item(item_id: uuid.UUID, llm: LLMClient, on_progress=None) -> str:
    """Returns the final stage: ready, failed or skipped."""
    item = await jobs.get_item(item_id)
    if item is None:
        return "failed"
    meta = item["metadata"]
    timings: dict[str, int] = {}
    last_write = 0.0

    async def progress(force: bool = False, **fields):
        nonlocal last_write
        now = time.monotonic()
        if force or now - last_write >= THROTTLE_S:
            await jobs.update_item(item_id, **fields)
            last_write = now
            if on_progress:
                on_progress({**fields})

    async def stage(name: str, pct: int, **extra):
        timings_start[name] = time.monotonic()
        await progress(True, stage=name, progress_pct=pct, **extra)

    def end(name: str):
        timings[name] = int((time.monotonic() - timings_start[name]) * 1000)

    timings_start: dict[str, float] = {}
    await jobs.update_item(item_id, started_at=datetime.now(timezone.utc))
    try:
        # ---------- validating ----------
        await stage("validating", 1)
        path = Path(item["file_path"])
        data = path.read_bytes()
        if not data.startswith(b"%PDF"):
            raise Stop("failed", "Not a valid PDF file.")
        try:
            doc = await asyncio.to_thread(pymupdf.open, stream=data, filetype="pdf")
        except Exception:
            raise Stop("failed", "The file could not be read as a PDF.")
        if doc.needs_pass:
            raise Stop("failed", "The PDF is password-protected.")
        sha = hashlib.sha256(data).hexdigest()
        async with pool().connection() as conn:
            dup = await (await conn.execute(
                "SELECT doc_id, version FROM documents WHERE sha256 = %s AND status = 'active'", (sha,)
            )).fetchone()
            same_doc = dup and dup["doc_id"] == meta["doc_id"] and dup["version"] == meta["version"]
            if dup and not (same_doc and item["replace_existing"]):  # replacing with the same file re-processes it
                raise Stop("skipped", f"Duplicate: this file is already indexed as {dup['doc_id']} version {dup['version']}.")
            existing = await (await conn.execute(
                "SELECT 1 FROM documents WHERE doc_id = %s AND version = %s AND status = 'active'",
                (meta["doc_id"], meta["version"]),
            )).fetchone()
        if existing and not item["replace_existing"]:
            raise Stop("failed", f"{meta['doc_id']} version {meta['version']} already exists. "
                                 "Upload it again with “Replace existing” ticked to replace it.")
        end("validating")

        # ---------- extracting text + finding clauses ----------
        pages_total = doc.page_count
        await stage("extracting", P_EXTRACT_START, pages_total=pages_total, pages_done=0)
        state = {"pages_done": 0}

        def on_page(done: int, total: int):
            state["pages_done"] = done

        task = asyncio.create_task(asyncio.to_thread(parse, doc, on_page))
        while not task.done():
            await asyncio.sleep(0.2)
            done = state["pages_done"]
            await progress(pages_done=done,
                           progress_pct=P_EXTRACT_START + int((P_EXTRACT_END - P_EXTRACT_START) * done / max(1, pages_total)))
        result: ParseResult = task.result()
        end("extracting")
        if not has_text_layer(result):
            raise Stop("failed", "Scanned PDF: it has no text layer. Run `ocrmypdf` on it and upload it again.")
        if not result.chunks:
            raise Stop("failed", "No text could be split into sections.")

        await stage("clauses", P_CLAUSES, pages_done=pages_total, clauses_found=len(result.chunks),
                    chunks_total=len(result.chunks), warnings=result.warnings)
        end("clauses")

        # ---------- embedding ----------
        await stage("embedding", P_EMBED_START, chunks_embedded=0)
        crumbs = [breadcrumb(meta, c) for c in result.chunks]
        texts = [f"{crumb}\n{c.text}" for crumb, c in zip(crumbs, result.chunks)]
        vectors: list[list[float]] = []
        try:
            for i in range(0, len(texts), settings.embed_batch):
                vectors.extend(await llm.embed_documents(texts[i:i + settings.embed_batch]))
                n = len(vectors)
                await progress(force=n == len(texts), chunks_embedded=n,
                               progress_pct=P_EMBED_START + int((P_EMBED_END - P_EMBED_START) * n / len(texts)))
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise Stop("failed", "Embedding service unavailable: is Ollama running?")
        end("embedding")

        # ---------- indexing (one transaction) ----------
        await stage("indexing", P_INDEX)
        dest = policy_path(meta["doc_id"], meta["version"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        rel_path = str(dest.relative_to(settings.data_dir))
        eff_from, eff_to = _to_date(meta["effective_from"]), _to_date(meta.get("effective_to"))
        rows = [
            (f"{meta['doc_id']}:{meta['version']}:{c.clause_no}", meta["doc_id"], meta["version"], meta["title"],
             meta["product_line"], meta.get("uin") or None, meta["branch"], eff_from, eff_to, c.clause_no,
             c.clause_title or None, crumb, c.page_start, c.page_end, seq, c.text, vec)
            for seq, (c, crumb, vec) in enumerate(zip(result.chunks, crumbs, vectors))
        ]
        async with pool().connection() as conn:
            async with conn.transaction():
                await conn.execute(
                    """INSERT INTO documents (doc_id, version, title, product_line, uin, branch, effective_from,
                           effective_to, file_path, sha256, pages, chunk_count, parse_mode, status, ingested_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'active', now())
                       ON CONFLICT (doc_id, version) DO UPDATE SET title = EXCLUDED.title,
                           product_line = EXCLUDED.product_line, uin = EXCLUDED.uin, branch = EXCLUDED.branch,
                           effective_from = EXCLUDED.effective_from, effective_to = EXCLUDED.effective_to,
                           file_path = EXCLUDED.file_path, sha256 = EXCLUDED.sha256, pages = EXCLUDED.pages,
                           chunk_count = EXCLUDED.chunk_count, parse_mode = EXCLUDED.parse_mode,
                           status = 'active', ingested_at = now()""",
                    (meta["doc_id"], meta["version"], meta["title"], meta["product_line"], meta.get("uin") or None,
                     meta["branch"], eff_from, eff_to, rel_path, sha, pages_total, len(rows), result.mode),
                )
                await conn.execute("DELETE FROM chunks WHERE doc_id = %s AND version = %s",
                                   (meta["doc_id"], meta["version"]))
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """INSERT INTO chunks (chunk_id, doc_id, version, title, product_line, uin, branch,
                               effective_from, effective_to, clause_no, clause_title, breadcrumb, page_start,
                               page_end, seq, text, embedding)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                        rows,
                    )
        end("indexing")
        await jobs.update_item(item_id, stage="ready", progress_pct=100, stage_timings=timings,
                               finished_at=datetime.now(timezone.utc))
        path.unlink(missing_ok=True)
        log_event("ingest_ready", item_id=item_id, doc_id=meta["doc_id"], version=meta["version"],
                  pages=pages_total, clauses=len(rows))
        if on_progress:
            on_progress({"stage": "ready", "progress_pct": 100})
        return "ready"

    except Stop as s:
        await jobs.update_item(item_id, stage=s.stage, error=s.message, stage_timings=timings,
                               finished_at=datetime.now(timezone.utc),
                               progress_pct=100 if s.stage == "skipped" else 0)
        if s.stage == "skipped":
            Path(item["file_path"]).unlink(missing_ok=True)
        log_event("ingest_stopped", item_id=item_id, stage=s.stage)
        if on_progress:
            on_progress({"stage": s.stage, "error": s.message})
        return s.stage
    except Exception as e:  # noqa: BLE001
        await jobs.update_item(item_id, stage="failed", error=f"Unexpected error ({type(e).__name__}). Try again.",
                               stage_timings=timings, finished_at=datetime.now(timezone.utc))
        log_event("ingest_error", item_id=item_id, error_code=type(e).__name__)
        if on_progress:
            on_progress({"stage": "failed", "error": type(e).__name__})
        return "failed"
