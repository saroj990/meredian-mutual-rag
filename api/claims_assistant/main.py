"""FastAPI app: the JSON/SSE API under /api, and the React build at /."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .acl import UserContext, current_user, load_users
from .config import settings
from .llm import get_llm
from .oplog import log_event


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.open_pool()
    for start in _startup_hooks:
        await start()
    log_event("startup", model=settings.chat_model)
    yield
    for stop in _shutdown_hooks:
        await stop()
    await db.close_pool()


_startup_hooks: list = []
_shutdown_hooks: list = []

app = FastAPI(title="Meridian Mutual Claims Assistant (POC)", lifespan=lifespan)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log_event("error", path=request.url.path, error_code=type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal error"})


# ---------- basic endpoints ----------

@app.get("/api/health")
async def health():
    status = {"database": False, "ollama": False, "models": {}}
    try:
        async with db.pool().connection() as conn:
            await conn.execute("SELECT 1")
        status["database"] = True
    except Exception:
        pass
    try:
        installed = await get_llm().installed_models()  # type: ignore[attr-defined]
        status["ollama"] = True
        for m in (settings.chat_model, settings.embed_model):
            status["models"][m] = any(i == m or i.startswith(m + ":") for i in installed)
    except Exception:
        pass
    return status


@app.get("/api/users")
async def list_users():
    return [
        {"user_id": u.user_id, "name": u.name, "branches": u.branches,
         "product_lines": u.product_lines, "role": u.role}
        for u in load_users().values()
    ]


@app.get("/api/me")
async def me(user: UserContext = Depends(current_user)):
    return {"user_id": user.user_id, "name": user.name, "branches": user.branches,
            "product_lines": user.product_lines, "role": user.role}


# ---------- routers ----------

from .routes import chat, documents, ingest  # noqa: E402

app.include_router(chat.router)
app.include_router(documents.router)
app.include_router(ingest.router)
_startup_hooks.extend(ingest.startup_hooks)
_shutdown_hooks.extend(ingest.shutdown_hooks)

try:
    from .routes import claims  # noqa: E402
    app.include_router(claims.router)
except ImportError:  # claims features are optional
    pass


# ---------- React build ----------

if settings.static_dir.exists():
    app.mount("/assets", StaticFiles(directory=settings.static_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        file = settings.static_dir / path
        if path and file.is_file():
            return FileResponse(file)
        return FileResponse(settings.static_dir / "index.html")
