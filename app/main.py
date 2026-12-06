import asyncio
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from app.api.ask import router as ask_router
from app.api.routes import router
from app.api.tools import router as tools_router
from app.db import get_conn
from app.logging_conf import setup_logging
from app.ui.routes import router as ui_router

setup_logging()
log = structlog.get_logger()


def _warm_up_embeddings() -> None:
    try:
        from app.embeddings import _model

        _model()
        log.info("embedding_model_ready")
    except Exception as exc:  # noqa: BLE001  searches will retry loading on first use
        log.warning("embedding_model_unavailable", error=str(exc)[:200])


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Load the embedding model in the background so the first question is not slow.
    asyncio.get_running_loop().run_in_executor(None, _warm_up_embeddings)
    yield


app = FastAPI(
    lifespan=lifespan,
    title="Invoice Review Copilot",
    version="0.3.0",
    description="Extracts invoices, checks them against contracts, and holds flagged ones "
    "for a named human to approve or reject.",
)
app.include_router(router)
app.include_router(tools_router)
app.include_router(ask_router)
app.include_router(ui_router)

app.mount(
    "/ui/static",
    StaticFiles(directory="app/ui/static"),
    name="ui-static",
)


@app.get("/health", tags=["system"])
def health() -> dict:
    """Liveness + database check."""
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        log.error("health_db_failed", error=str(exc))
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return {"status": "ok"}
