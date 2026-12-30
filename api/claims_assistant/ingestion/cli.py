"""Load documents without the UI, through the same pipeline as the upload page.

    python -m claims_assistant.ingestion.cli [metadata.csv]

Defaults to data/policies/metadata.csv. Files already indexed unchanged are
skipped; changed files replace the indexed version.
"""

from __future__ import annotations

import asyncio
import csv
import shutil
import sys
import uuid
from pathlib import Path

from .. import db
from ..config import settings
from ..llm import get_llm
from . import jobs
from .metadata import validate
from .pipeline import process_item


async def main(csv_path: Path) -> int:
    await db.open_pool()
    try:
        rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
        upload_dir = settings.storage_dir / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        entries = []
        for row in rows:
            meta, errors = validate(row)
            if errors:
                print(f"skip {row.get('file')}: {'; '.join(errors)}")
                continue
            dest = upload_dir / f"{uuid.uuid4()}.pdf"
            shutil.copyfile(csv_path.parent / row["file"], dest)
            entries.append({"filename": row["file"], "file_path": str(dest), "metadata": meta, "replace_existing": True})
        job_id, item_ids = await jobs.create_job("cli", entries)
        print(f"job {job_id}: {len(item_ids)} documents")
        failed = 0
        for entry, item_id in zip(entries, item_ids):
            def show(p, name=entry["filename"]):
                if "stage" in p:
                    print(f"  {name:32} {p['stage']:<11} {p.get('error', '')}")
            stage = await process_item(item_id, get_llm(), on_progress=show)
            failed += stage == "failed"
        await jobs.finish_job_if_done(job_id)
        return 1 if failed else 0
    finally:
        await db.close_pool()


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else settings.data_dir / "policies" / "metadata.csv"
    if not path.exists():
        sys.exit(f"No policy documents to load yet: {path} not found. See data/policies/README.md.")
    sys.exit(asyncio.run(main(path)))
