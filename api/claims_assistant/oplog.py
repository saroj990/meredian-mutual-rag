"""Operational log with an allow-list of fields.

Questions, answers, document text and claim data must never reach this log
(design Section 2.5). Only the fields below are written; anything else is dropped,
and string values are limited to short identifiers.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time

ALLOWED_FIELDS = {
    "event", "request_id", "user_hash", "mode", "status", "intent", "tool",
    "latency_ms", "ttft_ms", "tokens_in", "tokens_out", "chunks", "gate",
    "error_code", "job_id", "item_id", "stage", "doc_id", "version", "pages", "clauses",
    "http_status", "path", "model", "truncated", "instructions_removed", "injection_leak", "cached",
}
MAX_STRING = 80


def user_hash(user_id: str) -> str:
    return hashlib.sha256(user_id.encode()).hexdigest()[:12]


def _clean(value):
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    s = str(value)
    return s if len(s) <= MAX_STRING else s[:MAX_STRING] + "…"


def log_event(event: str, **fields) -> dict:
    record = {"ts": round(time.time(), 3), "event": event}
    for key, value in fields.items():
        if key in ALLOWED_FIELDS:
            record[key] = _clean(value)
    print(json.dumps(record), file=sys.stdout, flush=True)
    return record
