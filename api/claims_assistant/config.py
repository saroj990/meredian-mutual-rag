"""Settings, read once from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    database_url: str = _env("DATABASE_URL", "postgresql://sbilife_app:sbilife_app_local@localhost:5432/sbilife")
    ollama_url: str = _env("OLLAMA_URL", "http://localhost:11434")
    chat_model: str = _env("CHAT_MODEL", "qwen3:8b")
    embed_model: str = _env("EMBED_MODEL", "nomic-embed-text")
    num_ctx: int = int(_env("NUM_CTX", "8192"))
    keep_alive: str = _env("OLLAMA_KEEP_ALIVE", "30m")
    temperature: float = float(_env("TEMPERATURE", "0"))
    seed: int = int(_env("SEED", "42"))

    data_dir: Path = Path(_env("DATA_DIR", str(Path(__file__).resolve().parents[2] / "data")))
    static_dir: Path = Path(_env("STATIC_DIR", str(Path(__file__).resolve().parents[2] / "web" / "dist")))

    claims_api_url: str = _env("CLAIMS_API_URL", "http://localhost:8100")
    claims_api_key: str = _env("CLAIMS_API_KEY", "local-service-key")

    # Retrieval
    top_k: int = int(_env("TOP_K", "6"))
    candidates: int = int(_env("CANDIDATES", "20"))
    # Retrieval gate: the best chunk's cosine similarity must reach this, or the model is not called.
    gate_min_similarity: float = float(_env("GATE_MIN_SIMILARITY", "0.60"))
    history_turns: int = int(_env("HISTORY_TURNS", "3"))

    # Uploads
    max_upload_files: int = 10
    max_upload_mb: int = 25
    embed_batch: int = 16

    @property
    def users_file(self) -> Path:
        return self.data_dir / "users.yaml"

    @property
    def storage_dir(self) -> Path:
        return self.data_dir / "storage-sbi"  # separate from the master branch's uploads


settings = Settings()
