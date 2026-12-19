"""One background worker inside the API process: documents are processed one at a
time, because Ollama shares one GPU and parallel embedding would not be faster."""

from __future__ import annotations

import asyncio
import uuid

from ..llm import get_llm
from ..oplog import log_event
from . import jobs
from .pipeline import process_item


class Worker:
    def __init__(self):
        self.queue: asyncio.Queue[uuid.UUID] = asyncio.Queue()
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        for item_id in await jobs.recover_on_startup():
            self.queue.put_nowait(item_id)
        self.task = asyncio.create_task(self._run(), name="ingest-worker")

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass

    def enqueue(self, item_id: uuid.UUID) -> None:
        self.queue.put_nowait(item_id)

    async def _run(self) -> None:
        while True:
            item_id = await self.queue.get()
            try:
                await process_item(item_id, get_llm())
                item = await jobs.get_item(item_id)
                if item:
                    await jobs.finish_job_if_done(item["job_id"])
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - keep the worker alive
                log_event("worker_error", item_id=item_id, error_code=type(e).__name__)
            finally:
                self.queue.task_done()


worker = Worker()
