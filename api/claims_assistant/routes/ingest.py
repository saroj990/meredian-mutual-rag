"""Upload and ingestion endpoints (Phase 1)."""

from fastapi import APIRouter

router = APIRouter(prefix="/api/ingest")
startup_hooks: list = []
shutdown_hooks: list = []
