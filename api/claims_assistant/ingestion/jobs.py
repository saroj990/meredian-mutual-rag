"""Ingestion jobs and per-document progress, stored in Postgres so the upload page
can be refreshed, or reopened later, and still show the same state."""

from __future__ import annotations

import uuid
from typing import Any

from psycopg.types.json import Jsonb

from ..db import pool

TERMINAL = {"ready", "failed", "skipped", "interrupted"}
JSON_FIELDS = {"warnings", "stage_timings", "metadata"}
ITEM_FIELDS = (
    "item_id, job_id, seq, filename, metadata, replace_existing, doc_id, version, stage, progress_pct, "
    "pages_done, pages_total, clauses_found, chunks_embedded, chunks_total, warnings, error, "
    "stage_timings, started_at, finished_at"
)


async def create_job(created_by: str, files: list[dict]) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """files: [{filename, file_path, metadata, replace_existing}]"""
    async with pool().connection() as conn:
        job = await (await conn.execute(
            "INSERT INTO ingest_jobs (created_by) VALUES (%s) RETURNING job_id", (created_by,)
        )).fetchone()
        item_ids = []
        for seq, f in enumerate(files):
            meta = f["metadata"]
            row = await (await conn.execute(
                """INSERT INTO ingest_items (job_id, seq, filename, file_path, metadata, replace_existing, doc_id, version)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING item_id""",
                (job["job_id"], seq, f["filename"], f["file_path"], Jsonb(meta),
                 f.get("replace_existing", False), meta.get("doc_id"), meta.get("version")),
            )).fetchone()
            item_ids.append(row["item_id"])
    return job["job_id"], item_ids


async def get_item(item_id: uuid.UUID) -> dict | None:
    async with pool().connection() as conn:
        return await (await conn.execute(
            f"SELECT {ITEM_FIELDS}, file_path FROM ingest_items WHERE item_id = %s", (item_id,)
        )).fetchone()


async def update_item(item_id: uuid.UUID, **fields: Any) -> None:
    if not fields:
        return
    sets, values = [], []
    for k, v in fields.items():
        sets.append(f"{k} = %s")
        values.append(Jsonb(v) if k in JSON_FIELDS else v)
    values.append(item_id)
    async with pool().connection() as conn:
        await conn.execute(f"UPDATE ingest_items SET {', '.join(sets)} WHERE item_id = %s", values)


async def get_job(job_id: uuid.UUID) -> dict | None:
    async with pool().connection() as conn:
        job = await (await conn.execute(
            "SELECT job_id, created_by, status, created_at, finished_at FROM ingest_jobs WHERE job_id = %s",
            (job_id,),
        )).fetchone()
        if not job:
            return None
        items = await (await conn.execute(
            f"SELECT {ITEM_FIELDS} FROM ingest_items WHERE job_id = %s ORDER BY seq", (job_id,)
        )).fetchall()
    job["items"] = items
    done = sum(1 for i in items if i["stage"] in TERMINAL)
    job["summary"] = {
        "total": len(items),
        "finished": done,
        "ready": sum(1 for i in items if i["stage"] == "ready"),
        "failed": sum(1 for i in items if i["stage"] in ("failed", "interrupted")),
        "skipped": sum(1 for i in items if i["stage"] == "skipped"),
        "progress_pct": round(sum(100 if i["stage"] in TERMINAL else i["progress_pct"] for i in items) / max(1, len(items))),
    }
    return job


async def list_jobs(limit: int = 10) -> list[dict]:
    async with pool().connection() as conn:
        return await (await conn.execute(
            """SELECT j.job_id, j.created_by, j.status, j.created_at, j.finished_at,
                      count(i.*) AS total,
                      count(*) FILTER (WHERE i.stage = 'ready') AS ready,
                      count(*) FILTER (WHERE i.stage IN ('failed', 'interrupted')) AS failed
               FROM ingest_jobs j LEFT JOIN ingest_items i USING (job_id)
               GROUP BY j.job_id ORDER BY j.created_at DESC LIMIT %s""",
            (limit,),
        )).fetchall()


async def finish_job_if_done(job_id: uuid.UUID) -> None:
    async with pool().connection() as conn:
        await conn.execute(
            """UPDATE ingest_jobs SET status = 'done', finished_at = now()
               WHERE job_id = %s AND status = 'running'
                 AND NOT EXISTS (SELECT 1 FROM ingest_items WHERE job_id = %s
                                 AND stage NOT IN ('ready', 'failed', 'skipped', 'interrupted'))""",
            (job_id, job_id),
        )


async def reset_for_retry(item_id: uuid.UUID) -> uuid.UUID | None:
    """Put a failed or interrupted document back in the queue. Returns its job_id."""
    async with pool().connection() as conn:
        row = await (await conn.execute(
            """UPDATE ingest_items SET stage = 'waiting', progress_pct = 0, pages_done = 0, clauses_found = 0,
                   chunks_embedded = 0, chunks_total = 0, warnings = '[]', error = NULL,
                   stage_timings = '{}', started_at = NULL, finished_at = NULL
               WHERE item_id = %s AND stage IN ('failed', 'interrupted') RETURNING job_id""",
            (item_id,),
        )).fetchone()
        if row:
            await conn.execute(
                "UPDATE ingest_jobs SET status = 'running', finished_at = NULL WHERE job_id = %s", (row["job_id"],)
            )
            return row["job_id"]
    return None


async def recover_on_startup() -> list[uuid.UUID]:
    """After a restart: documents that were mid-way are marked interrupted (Retry button);
    documents still waiting are returned so they can be queued again."""
    async with pool().connection() as conn:
        await conn.execute(
            """UPDATE ingest_items SET stage = 'interrupted', error = 'The app restarted while this document was being processed.',
                   finished_at = now()
               WHERE stage NOT IN ('waiting', 'ready', 'failed', 'skipped', 'interrupted')"""
        )
        rows = await (await conn.execute(
            "SELECT item_id FROM ingest_items WHERE stage = 'waiting' ORDER BY job_id, seq"
        )).fetchall()
        jobs = await (await conn.execute("SELECT job_id FROM ingest_jobs WHERE status = 'running'")).fetchall()
    for j in jobs:
        await finish_job_if_done(j["job_id"])
    return [r["item_id"] for r in rows]
